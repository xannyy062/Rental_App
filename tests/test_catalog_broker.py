"""Catalog deliveries acknowledge only completed or durably transferred work."""

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pamqp.commands import Basic

from rental_app.catalog.broker import QUEUE, consume_one, declare, relay_one, retry_queue
from rental_app.catalog.event_delivery import ListingEventV1
from rental_app.catalog.ports import PublicTariffCache


def event() -> ListingEventV1:
    return ListingEventV1(
        schema_version=1,
        event_id=uuid4(),
        event_type="ListingHidden",
        occurred_at=datetime.now(UTC),
        listing_id=uuid4(),
        affected_version_ids=(uuid4(),),
    )


@pytest.mark.asyncio
async def test_catalog_declares_separate_retry_queues() -> None:
    channel = AsyncMock()
    exchange, queue = await declare(channel)
    assert exchange is channel.declare_exchange.return_value
    assert queue.bind.await_count == 4
    first = channel.declare_queue.await_args_list[2]
    assert first.args == (retry_queue(1),)
    assert first.kwargs["arguments"]["x-dead-letter-routing-key"] == QUEUE
    assert first.kwargs["arguments"]["x-dead-letter-strategy"] == "at-least-once"


@pytest.mark.asyncio
async def test_catalog_relay_mark_after_confirm() -> None:
    snapshot = event()
    row = snapshot.model_dump(exclude={"schema_version"})
    db = AsyncMock()
    db.fetchrow.side_effect = [None, row, row]
    remote = AsyncMock()
    remote.publish.side_effect = [Basic.Ack(), TimeoutError()]

    @asynccontextmanager
    async def connections():
        yield db

    assert not await relay_one(connections, remote)
    assert await relay_one(connections, remote)
    assert "published_at=clock_timestamp()" in db.execute.await_args.args[0]
    message = remote.publish.await_args.args[0]
    assert message.message_id == str(snapshot.event_id)
    assert remote.publish.await_args.kwargs["mandatory"]
    with pytest.raises(TimeoutError):
        await relay_one(connections, remote)
    assert "next_attempt_at=clock_timestamp()" in db.execute.await_args.args[0]


@pytest.mark.asyncio
async def test_catalog_retries_on_its_own_queue_before_ack() -> None:
    snapshot = event()
    message = MagicMock(
        body=snapshot.model_dump_json().encode(), message_id=str(snapshot.event_id), headers={}
    )
    message.ack = AsyncMock()
    queue, remote = AsyncMock(), AsyncMock()
    queue.get.side_effect = [None, message, message, message, message]
    cache = AsyncMock(spec=PublicTariffCache)
    cache.invalidate.side_effect = [False, False, False, True]
    remote.publish.side_effect = [TimeoutError(), Basic.Ack(), Basic.Ack()]
    assert not await consume_one(queue, remote, cache)
    with pytest.raises(TimeoutError):
        await consume_one(queue, remote, cache)
    message.ack.assert_not_awaited()

    assert await consume_one(queue, remote, cache)
    assert remote.publish.await_args.kwargs["routing_key"] == retry_queue(1)
    assert remote.publish.await_args.args[0].expiration is not None
    message.ack.assert_awaited_once()

    message.headers = {"catalog-attempt": 3}
    assert await consume_one(queue, remote, cache)
    assert remote.publish.await_args.kwargs["routing_key"] == f"{QUEUE}.dlq"
    data = json.loads(remote.publish.await_args.args[0].body)
    assert data["attempts"] == 4
    assert data["event_type"] == "ListingHidden"

    assert await consume_one(queue, remote, cache)
    assert remote.publish.await_count == 3


@pytest.mark.asyncio
async def test_invalid_catalog_delivery_does_not_send_raw_data() -> None:
    message = MagicMock(body=b"broken payload", message_id="non-uuid", headers={})
    message.ack = AsyncMock()
    queue, remote = AsyncMock(), AsyncMock()
    queue.get.return_value = message
    remote.publish.return_value = Basic.Ack()
    cache = AsyncMock(spec=PublicTariffCache)
    assert await consume_one(queue, remote, cache)
    content = json.loads(remote.publish.await_args.args[0].body)
    assert content["error"] == "INVALID_CATALOG_EVENT"
    assert content["event_id"] is None
    assert b"broken payload" not in remote.publish.await_args.args[0].body
    cache.invalidate.assert_not_awaited()
    message.ack.assert_awaited_once()
