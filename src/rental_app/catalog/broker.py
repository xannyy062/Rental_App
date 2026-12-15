"""Catalog outbox relay and isolated RabbitMQ cache subscription."""

import asyncio
import json
import random
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import aio_pika
import structlog
from aio_pika.abc import AbstractChannel, AbstractExchange, AbstractQueue
from aio_pika.exceptions import AMQPException
from asyncpg import InterfaceError, PostgresError
from pamqp.commands import Basic
from yarl import URL

from rental_app.bookings.v1_booking import Connections
from rental_app.catalog.event_delivery import CacheDelivery, ListingEventV1, handle_cache_delivery
from rental_app.catalog.ports import PublicTariffCache

logger = structlog.get_logger()
EXCHANGE = "catalog.events"
QUEUE = "catalog.cache-invalidation.v1"
ROUTING = {
    "ListingRevised": "catalog.listing.revised",
    "ListingApproved": "catalog.listing.approved",
    "ListingHidden": "catalog.listing.hidden",
    "ListingRestored": "catalog.listing.restored",
}
DELAYS = (2, 6, 16)
LEASE_SECONDS = 45


def retry_queue(attempt: int) -> str:
    return f"{QUEUE}.retry.{attempt}"


async def declare(channel: AbstractChannel) -> tuple[AbstractExchange, AbstractQueue]:
    exchange = await channel.declare_exchange(EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
    queue = await channel.declare_queue(QUEUE, durable=True)
    for route in ROUTING.values():
        await queue.bind(exchange, routing_key=route)
    await channel.declare_queue(f"{QUEUE}.dlq", durable=True)
    for attempt in range(1, len(DELAYS) + 1):
        await channel.declare_queue(
            retry_queue(attempt),
            durable=True,
            arguments={
                "x-queue-type": "quorum",
                "x-overflow": "reject-publish",
                "x-dead-letter-strategy": "at-least-once",
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": QUEUE,
            },
        )
    return exchange, queue


async def publish(
    exchange: AbstractExchange,
    key: str,
    body: bytes,
    message_id: str,
    *,
    attempt: int = 0,
    delay: timedelta | None = None,
) -> None:
    result = await exchange.publish(
        aio_pika.Message(
            body,
            message_id=message_id,
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            headers={"catalog-attempt": attempt},
            expiration=delay,
        ),
        routing_key=key,
        mandatory=True,
        timeout=5,
    )
    if not isinstance(result, Basic.Ack):
        raise RuntimeError("RabbitMQ did not confirm catalog publication")


async def relay_one(connections: Connections, exchange: AbstractExchange) -> bool:
    token = uuid4()
    async with connections() as db:
        row = await db.fetchrow(
            """
            WITH candidate AS (
                SELECT id FROM catalog_cache_outbox WHERE published_at IS NULL
                  AND next_attempt_at <= clock_timestamp()
                  AND (lease_until IS NULL OR lease_until <= clock_timestamp())
                ORDER BY next_attempt_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE catalog_cache_outbox AS e SET lease_token=$1,
                lease_until=clock_timestamp()+make_interval(secs => $2)
            FROM candidate WHERE e.id=candidate.id
            RETURNING e.id AS event_id,event_type,occurred_at,listing_id,affected_version_ids
            """,
            token,
            LEASE_SECONDS,
        )
    if row is None:
        return False
    event = ListingEventV1(
        schema_version=1,
        event_id=row["event_id"],
        event_type=row["event_type"],
        occurred_at=row["occurred_at"],
        listing_id=row["listing_id"],
        affected_version_ids=tuple(row["affected_version_ids"]),
    )
    try:
        await publish(
            exchange,
            ROUTING[event.event_type],
            event.model_dump_json().encode(),
            str(event.event_id),
        )
    except (AMQPException, OSError, TimeoutError, RuntimeError):
        async with connections() as db:
            await db.execute(
                """
                UPDATE catalog_cache_outbox SET lease_token=NULL,lease_until=NULL,
                    next_attempt_at=clock_timestamp()+interval '5 seconds'
                WHERE id=$1 AND lease_token=$2
                """,
                event.event_id,
                token,
            )
        raise
    async with connections() as db:
        await db.execute(
            """
            UPDATE catalog_cache_outbox SET published_at=clock_timestamp(),
                lease_token=NULL,lease_until=NULL WHERE id=$1 AND lease_token=$2
            """,
            event.event_id,
            token,
        )
    return True


def safe_id(identifier: str | None) -> str | None:
    try:
        return str(UUID(identifier)) if identifier is not None else None
    except ValueError:
        return None


async def consume_one(
    queue: AbstractQueue, direct: AbstractExchange, cache: PublicTariffCache
) -> bool:
    message = await queue.get(fail=False, timeout=5)
    if message is None:
        return False
    result = await handle_cache_delivery(cache, message.body, message.message_id)
    header = message.headers.get("catalog-attempt", 0)
    attempt = header if type(header) is int and 0 <= header <= len(DELAYS) else len(DELAYS)
    identifier = safe_id(message.message_id)
    if result is CacheDelivery.RETRY and attempt < len(DELAYS) and identifier is not None:
        cap = DELAYS[attempt]
        await publish(
            direct,
            retry_queue(attempt + 1),
            message.body,
            identifier,
            attempt=attempt + 1,
            delay=timedelta(seconds=random.uniform(cap / 2, cap)),
        )
    elif result in {CacheDelivery.INVALID, CacheDelivery.RETRY}:
        reason = "CACHE_UNAVAILABLE" if result is CacheDelivery.RETRY else "INVALID_CATALOG_EVENT"
        kind = None
        if result is CacheDelivery.RETRY:
            kind = ListingEventV1.model_validate_json(message.body, strict=True).event_type
        payload = json.dumps(
            {
                "schema_version": 1,
                "event_id": identifier,
                "event_type": kind,
                "consumer": QUEUE,
                "attempts": attempt + 1,
                "error": reason,
                "failed_at": datetime.now(UTC).isoformat(),
            }
        ).encode()
        await publish(direct, f"{QUEUE}.dlq", payload, identifier or str(uuid4()))
    # Keep the original until the cache or the durable retry / DLQ accepts it.
    await message.ack()
    return True


async def run_catalog(connections: Connections, url: str, cache: PublicTariffCache) -> None:
    while True:
        try:
            async with aio_pika.RobustConnection(
                URL(url), fail_fast=False, reconnect_interval=2
            ) as broker:
                await broker.connect(timeout=5)
                channel = await broker.channel(publisher_confirms=True, on_return_raises=True)
                exchange, queue = await declare(channel)
                while True:
                    work = await relay_one(connections, exchange)
                    work |= await consume_one(queue, channel.default_exchange, cache)
                    if not work:
                        await asyncio.sleep(0.5)
        except (AMQPException, InterfaceError, PostgresError, OSError, TimeoutError, RuntimeError):
            logger.warning("catalog_broker_unavailable")
            await asyncio.sleep(2)
