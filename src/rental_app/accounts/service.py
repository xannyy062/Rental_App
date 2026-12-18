"""Account and session use cases."""

from dataclasses import dataclass
from uuid import uuid4

from rental_app.accounts.ports import Account, AccountStore, AccountStores
from rental_app.accounts.security import Credentials, InvalidCredentialError, token_digest


@dataclass(frozen=True)
class Session:
    access: str
    refresh: str


class AccountService:
    def __init__(self, stores: AccountStores, credentials: Credentials) -> None:
        self._stores = stores
        self._credentials = credentials

    async def register(self, email: str, phone: str, name: str, password: str) -> Account:
        encoded = await self._credentials.hash_password(password)
        async with self._stores(False) as store:
            return await store.add(uuid4(), email.casefold(), phone, name, encoded)

    async def login(self, email: str, password: str) -> Session:
        async with self._stores(False) as store:
            candidate = await store.find_for_login(email.casefold())
        if (
            not await self._credentials.matches_password(
                None if candidate is None else candidate[1], password
            )
            or candidate is None
        ):
            raise InvalidCredentialError
        async with self._stores(False) as store:
            return await self._issue(store, candidate[0])

    async def authenticate(self, access: str) -> Account:
        claims = self._credentials.read(access, "access")
        async with self._stores(False) as store:
            account = await store.get(claims.account_id)
        if account is None:
            raise InvalidCredentialError
        return account

    async def refresh(self, token: str, expected_account: str | None = None) -> Session:
        claims = self._credentials.read_refresh(token, expected_account)
        async with self._stores(True) as store:
            if not await store.revoke_session(
                claims.token_id, claims.account_id, token_digest(token)
            ):
                raise InvalidCredentialError
            account = await store.get(claims.account_id)
            if account is None:
                raise InvalidCredentialError
            return await self._issue(store, account)

    async def logout(self, token: str, expected_account: str | None = None) -> None:
        claims = self._credentials.read_refresh(token, expected_account)
        async with self._stores(False) as store:
            if not await store.revoke_session(
                claims.token_id, claims.account_id, token_digest(token)
            ):
                raise InvalidCredentialError

    async def _issue(self, store: AccountStore, account: Account) -> Session:
        access, _ = self._credentials.issue(account.id, "access")
        refresh, claims = self._credentials.issue(account.id, "refresh")
        await store.add_session(
            claims.token_id, account.id, token_digest(refresh), claims.expires_at
        )
        return Session(access, refresh)
