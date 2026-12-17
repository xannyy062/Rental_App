"""Credential primitives; no transport or database concerns."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from typing import Final, Literal
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

ACCESS_SECONDS: Final = 900
REFRESH_SECONDS: Final = 604800
ISSUER: Final = "rental-app"
ALGORITHM: Final = "HS256"
type TokenKind = Literal["access", "refresh"]


class InvalidCredentialError(ValueError):
    """The supplied credential cannot be used."""


@dataclass(frozen=True)
class TokenClaims:
    account_id: UUID
    token_id: UUID
    expires_at: datetime


class Credentials:
    def __init__(self, secret: str, dummy_hash: str) -> None:
        self._secret = secret
        self._dummy_hash = dummy_hash
        self._hasher = make_hasher()
        self._slots = asyncio.Semaphore(8)

    async def hash_password(self, password: str) -> str:
        async with self._slots:
            return await asyncio.to_thread(self._hasher.hash, password)

    async def matches_password(self, encoded: str | None, password: str) -> bool:
        try:
            async with self._slots:
                valid = await asyncio.to_thread(
                    self._hasher.verify, encoded or self._dummy_hash, password
                )
        except InvalidHashError:
            async with self._slots:
                with suppress(VerificationError):
                    await asyncio.to_thread(self._hasher.verify, self._dummy_hash, password)
            return False
        except VerificationError:
            return False
        return encoded is not None and valid

    def issue(self, account_id: UUID, kind: TokenKind) -> tuple[str, TokenClaims]:
        now = datetime.now(UTC)
        expires = now + timedelta(seconds=ACCESS_SECONDS if kind == "access" else REFRESH_SECONDS)
        claims = TokenClaims(account_id, uuid4(), expires)
        return (
            jwt.encode(
                {
                    "sub": str(account_id),
                    "jti": str(claims.token_id),
                    "typ": kind,
                    "iat": now,
                    "exp": expires,
                    "iss": ISSUER,
                    "aud": f"{ISSUER}-{kind}",
                },
                self._secret,
                algorithm=ALGORITHM,
            ),
            claims,
        )

    def read_refresh(self, token: str, expected_account: str | None) -> TokenClaims:
        claims = self.read(token, "refresh")
        # A cookie is shared across tabs. An old tab must not rotate a new user's session.
        if expected_account is not None and str(claims.account_id) != expected_account:
            raise InvalidCredentialError
        return claims

    def read(self, token: str, kind: TokenKind) -> TokenClaims:
        try:
            raw = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],
                issuer=ISSUER,
                audience=f"{ISSUER}-{kind}",
                options={"require": ["sub", "jti", "typ", "iat", "exp", "iss", "aud"]},
            )
            if raw["typ"] != kind:
                raise InvalidCredentialError
            return TokenClaims(
                UUID(raw["sub"]), UUID(raw["jti"]), datetime.fromtimestamp(raw["exp"], UTC)
            )
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError) as error:
            raise InvalidCredentialError from error


def token_digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def make_hasher() -> PasswordHasher:
    return PasswordHasher(time_cost=3, memory_cost=32768, parallelism=2, type=Type.ID)


async def create_credentials(secret: str) -> Credentials:
    symbolic_password = token_urlsafe(32)
    dummy_hash = await asyncio.to_thread(make_hasher().hash, symbolic_password)
    return Credentials(secret, dummy_hash)
