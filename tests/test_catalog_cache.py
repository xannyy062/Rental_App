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
    present, missing, invalid = [(uuid4(), uuid4()) for _ in range(3)]
    payload = '[{"type":"daily","rate":"100.00","currency":"RUB"}]'
    fetch = AsyncMock(return_value=[payload, None, '[{"private_address":"do not serve"}]'])
    monkeypatch.setattr(cache.client, "mget", fetch)
    try:
        assert await cache.get_many([]) == {}
        assert await cache.get_many([present, missing, invalid]) == {present: payload}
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
