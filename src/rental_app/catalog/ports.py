"""Interfaces for the optional public, versioned catalog cache."""

from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID

type CardVersion = tuple[UUID, UUID]


class PublicTariffCache(Protocol):
    async def get_many(self, cards: Sequence[CardVersion]) -> dict[CardVersion, str] | None:
        """Return cached JSON projections, or None if the cache cannot be reached."""
        ...

    async def put_many(self, entries: Mapping[CardVersion, str]) -> None: ...

    async def invalidate(self, cards: Sequence[CardVersion]) -> bool:
        """Return False on failure so a future event consumer can retry."""
        ...
