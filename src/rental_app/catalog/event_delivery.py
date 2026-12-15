"""Translate catalog event deliveries into retryable invalidation outcomes."""

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from rental_app.catalog.invalidation import LISTING_EVENTS, invalidate_listing_event
from rental_app.catalog.ports import PublicTariffCache


class ListingEventV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    event_id: UUID
    event_type: str
    occurred_at: AwareDatetime
    listing_id: UUID
    affected_version_ids: Annotated[tuple[UUID, ...], Field(min_length=1, max_length=100)]


class CacheDelivery(StrEnum):
    APPLIED = "applied"
    IGNORED = "ignored"
    RETRY = "retry"
    INVALID = "invalid"


async def handle_cache_delivery(
    cache: PublicTariffCache, body: bytes, message_id: str | None
) -> CacheDelivery:
    """Keep the broker-specific ACK, delayed retry and DLQ outside the catalog."""
    try:
        event = ListingEventV1.model_validate_json(body, strict=True)
    except ValidationError:
        return CacheDelivery.INVALID
    if str(event.event_id) != message_id:
        return CacheDelivery.INVALID
    if event.event_type not in LISTING_EVENTS:
        return CacheDelivery.IGNORED
    versions = tuple(dict.fromkeys(event.affected_version_ids))
    applied = await invalidate_listing_event(cache, event.event_type, event.listing_id, versions)
    return CacheDelivery.APPLIED if applied else CacheDelivery.RETRY
