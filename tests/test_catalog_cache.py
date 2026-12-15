"""The cache accepts only complete public tariff values and fails open on read."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from redis.exceptions import ConnectionError

from rental_app.catalog.valkey import ValkeyTariffCache


@pytest.mark.asyncio
async def test_batch_reads_ignore_bad_values_and_report_transport_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = ValkeyTariffCache("redis://127.0.0.1:1/15", 5)
    present, missing, invalid, corrupt, neighbor = [(uuid4(), uuid4()) for _ in range(5)]
    payload = '[{"type":"daily","rate":"100.00","currency":"RUB"}]'
    fetch = AsyncMock(
        return_value=[
            payload.encode(),
            None,
            b'[{"private_address":"do not serve"}]',
            b"\xff",
            b"[]",
        ]
    )
    monkeypatch.setattr(cache.client, "mget", fetch)
    try:
        assert await cache.get_many([]) == {}
        assert await cache.get_many([present, missing, invalid, corrupt, neighbor]) == {
            present: payload,
            neighbor: "[]",
        }
        fetch.side_effect = ConnectionError("unavailable")
        assert await cache.get_many([present]) is None
        await cache.put_many({})
        assert await cache.invalidate([])
    finally:
        await cache.close()


@pytest.mark.asyncio
async def test_listing_event_invalidation_can_be_retried() -> None:
    from rental_app.catalog.invalidation import invalidate_listing_event
    from rental_app.catalog.ports import PublicTariffCache

    listing, old, new = uuid4(), uuid4(), uuid4()
    cache = AsyncMock(spec=PublicTariffCache)
    cache.invalidate.side_effect = [False, True]
    assert await invalidate_listing_event(cache, "BookingCreated", listing, [old])
    cache.invalidate.assert_not_awaited()
    assert not await invalidate_listing_event(cache, "ListingRevised", listing, [old, new])
    assert await invalidate_listing_event(cache, "ListingRevised", listing, [old, new])
    cache.invalidate.assert_awaited_with([(listing, old), (listing, new)])
    assert cache.invalidate.await_count == 2


@pytest.mark.asyncio
async def test_catalog_delivery_distinguishes_retry_skip_and_invalid() -> None:
    import json
    from datetime import UTC, datetime

    from rental_app.catalog.event_delivery import CacheDelivery, handle_cache_delivery
    from rental_app.catalog.ports import PublicTariffCache

    event_id, listing, old, new = (str(uuid4()) for _ in range(4))
    event = {
        "schema_version": 1,
        "event_id": event_id,
        "event_type": "ListingRevised",
        "occurred_at": datetime.now(UTC).isoformat(),
        "listing_id": listing,
        "affected_version_ids": [old, new, old],
    }
    cache = AsyncMock(spec=PublicTariffCache)
    cache.invalidate.side_effect = [False, True, True, True, True, True]

    def body(**changes: object) -> bytes:
        return json.dumps(event | changes).encode()

    assert await handle_cache_delivery(cache, body(), None) is CacheDelivery.INVALID
    assert (
        await handle_cache_delivery(cache, body(schema_version=2), event_id)
        is CacheDelivery.INVALID
    )
    assert (
        await handle_cache_delivery(cache, body(affected_version_ids=[]), event_id)
        is CacheDelivery.INVALID
    )
    assert (
        await handle_cache_delivery(cache, body(event_type="ListingFuture"), event_id)
        is CacheDelivery.IGNORED
    )
    cache.invalidate.assert_not_awaited()

    assert await handle_cache_delivery(cache, body(), event_id) is CacheDelivery.RETRY
    assert await handle_cache_delivery(cache, body(), event_id) is CacheDelivery.APPLIED
    # Redelivery after success is safe: the operation deletes the same keys.
    assert await handle_cache_delivery(cache, body(), event_id) is CacheDelivery.APPLIED
    for kind in ("ListingApproved", "ListingHidden", "ListingRestored"):
        assert (
            await handle_cache_delivery(cache, body(event_type=kind), event_id)
            is CacheDelivery.APPLIED
        )
    assert len(cache.invalidate.await_args_list) == 6
    for invocation in cache.invalidate.await_args_list:
        assert [(str(a), str(b)) for a, b in invocation.args[0]] == [(listing, old), (listing, new)]
