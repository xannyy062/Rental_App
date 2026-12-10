"""Accounts-owned public types and storage protocol."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID


class DuplicateEmailError(ValueError):
    """The normalized account email is already in use."""


class AccountStoreError(RuntimeError):
    """Account persistence is temporarily unavailable."""


@dataclass(frozen=True)
class Account:
    id: UUID
    email: str
    phone: str
    display_name: str
    status: Literal["ACTIVE", "BLOCKED"]
    is_moderator: bool


class AccountStore(Protocol):
    async def get(self, account_id: UUID) -> Account | None: ...
    async def find_for_login(self, email: str) -> tuple[Account, str] | None: ...
    async def add(
        self, account_id: UUID, email: str, phone: str, display_name: str, password_hash: str
    ) -> Account: ...
    async def add_session(
        self, session_id: UUID, account_id: UUID, digest: str, expires_at: datetime
    ) -> None: ...
    async def revoke_session(self, session_id: UUID, account_id: UUID, digest: str) -> bool: ...


type AccountStores = Callable[[bool], AbstractAsyncContextManager[AccountStore]]
