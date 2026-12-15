"""Broker-independent target for post-commit listing events."""

from collections.abc import Sequence
from uuid import UUID

from rental_app.catalog.ports import PublicTariffCache

LISTING_EVENTS = frozenset(
    {"ListingRevised", "ListingApproved", "ListingHidden", "ListingRestored"}
)


async def invalidate_listing_event(
    cache: PublicTariffCache,
    event_type: str,
    listing_id: UUID,
    affected_version_ids: Sequence[UUID],
) -> bool:
    """Map listing events to exact keys; False asks the caller to retry delivery."""
    if event_type not in LISTING_EVENTS:
        return True
    return await cache.invalidate([(listing_id, version) for version in affected_version_ids])
