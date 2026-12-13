"""Parameterized PostgreSQL persistence for accounts and refresh sessions."""

from datetime import datetime
from uuid import UUID

from asyncpg import Connection, Record, UniqueViolationError

from rental_app.accounts.ports import Account, AccountStoreError, DuplicateEmailError

ACCOUNT_COLUMNS = "id, email, phone, display_name, status, is_moderator"
ACCOUNT_BY_ID = f"SELECT {ACCOUNT_COLUMNS} FROM accounts WHERE id = $1"
ACCOUNT_BY_EMAIL = f"SELECT {ACCOUNT_COLUMNS}, password_hash FROM accounts WHERE email = $1"
INSERT_ACCOUNT = f"""
    INSERT INTO accounts (id, email, phone, display_name, password_hash, status)
    VALUES ($1, $2, $3, $4, $5, 'ACTIVE')
    RETURNING {ACCOUNT_COLUMNS}
"""
INSERT_SESSION = """
    INSERT INTO refresh_sessions (id, account_id, token_digest, expires_at)
    VALUES ($1, $2, $3, $4)
"""
REVOKE_SESSION = """
    UPDATE refresh_sessions SET revoked_at = now()
    WHERE id = $1 AND account_id = $2 AND token_digest = $3
        AND revoked_at IS NULL AND expires_at > now()
    RETURNING id
"""


def to_account(row: Record) -> Account:
    status = row["status"]
    if status not in {"ACTIVE", "BLOCKED"}:
        raise AccountStoreError("Invalid persisted account state")
    return Account(
        id=UUID(str(row["id"])),
        email=str(row["email"]),
        phone=str(row["phone"]),
        display_name=str(row["display_name"]),
        status=status,
        is_moderator=bool(row["is_moderator"]),
    )


class PostgresAccounts:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def get(self, account_id: UUID) -> Account | None:
        row = await self.connection.fetchrow(ACCOUNT_BY_ID, account_id)
        return None if row is None else to_account(row)

    async def find_for_login(self, email: str) -> tuple[Account, str] | None:
        row = await self.connection.fetchrow(ACCOUNT_BY_EMAIL, email)
        return None if row is None else (to_account(row), str(row["password_hash"]))

    async def add(
        self, account_id: UUID, email: str, phone: str, display_name: str, password_hash: str
    ) -> Account:
        try:
            row = await self.connection.fetchrow(
                INSERT_ACCOUNT, account_id, email, phone, display_name, password_hash
            )
        except UniqueViolationError as error:
            if error.constraint_name == "accounts_email_key":
                raise DuplicateEmailError from None
            raise
        if row is None:
            raise RuntimeError("Account insert did not return a row")
        return to_account(row)

    async def add_session(
        self, session_id: UUID, account_id: UUID, digest: str, expires_at: datetime
    ) -> None:
        await self.connection.execute(INSERT_SESSION, session_id, account_id, digest, expires_at)

    async def revoke_session(self, session_id: UUID, account_id: UUID, digest: str) -> bool:
        return bool(await self.connection.fetchval(REVOKE_SESSION, session_id, account_id, digest))
