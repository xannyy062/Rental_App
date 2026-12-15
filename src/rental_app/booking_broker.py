"""RabbitMQ relay and isolated booking subscriptions."""

import asyncio
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import aio_pika
import structlog
from aio_pika.abc import AbstractChannel, AbstractExchange, AbstractQueue
from aio_pika.exceptions import AMQPException
from asyncpg import InterfaceError, PostgresError
from pamqp.commands import Basic
from yarl import URL

from rental_app.booking_events import (
    EXCHANGE,
    NOTIFICATIONS,
    PDF,
    ROUTING,
    BookingEvent,
    UnknownEvent,
    decode_event,
    known_event,
)
from rental_app.booking_mail import LEASE_SECONDS, claim_dead_letter, register_event
from rental_app.bookings.v1_booking import Connections

logger = structlog.get_logger()


async def publish(exchange: AbstractExchange, key: str, body: bytes, message_id: str) -> None:
    result = await exchange.publish(
        aio_pika.Message(
            body,
            message_id=message_id,
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        ),
        routing_key=key,
        mandatory=True,
        timeout=5,
    )
    if not isinstance(result, Basic.Ack):
        raise RuntimeError("RabbitMQ did not confirm publication")


async def declare(
    channel: AbstractChannel,
) -> tuple[AbstractExchange, AbstractQueue, AbstractQueue]:
    exchange = await channel.declare_exchange(EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
    notifications = await channel.declare_queue(NOTIFICATIONS, durable=True)
    pdf = await channel.declare_queue(PDF, durable=True)
    for name in (NOTIFICATIONS, PDF):
        await channel.declare_queue(f"{name}.dlq", durable=True)
    for key in ROUTING.values():
        await notifications.bind(exchange, routing_key=key)
    await pdf.bind(exchange, routing_key=ROUTING["BookingConfirmed"])
    return exchange, notifications, pdf


async def relay_one(connections: Connections, exchange: AbstractExchange) -> bool:
    token = uuid4()
    async with connections() as db:
        row = await db.fetchrow(
            """
            WITH candidate AS (
                SELECT id FROM outbox_events WHERE published_at IS NULL
                  AND next_attempt_at <= clock_timestamp()
                  AND (lease_until IS NULL OR lease_until<=clock_timestamp())
                ORDER BY next_attempt_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE outbox_events AS e SET lease_token=$1,
                lease_until=clock_timestamp()+make_interval(secs => $2)
            FROM candidate WHERE e.id=candidate.id
            RETURNING e.id AS event_id,event_type,occurred_at,aggregate_id AS booking_id,
                listing_id,availability_unit_id
            """,
            token,
            LEASE_SECONDS,
        )
    if row is None:
        return False
    event = BookingEvent.model_validate(dict(row))
    try:
        await publish(
            exchange, event.routing_key, event.model_dump_json().encode(), str(event.event_id)
        )
    except (AMQPException, OSError, TimeoutError, RuntimeError):
        async with connections() as db:
            await db.execute(
                """
                UPDATE outbox_events SET lease_token=NULL,lease_until=NULL,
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
            UPDATE outbox_events SET published_at=clock_timestamp(),
                lease_token=NULL,lease_until=NULL WHERE id=$1 AND lease_token=$2
            """,
            event.event_id,
            token,
        )
    logger.info("booking_event_published", event_id=str(event.event_id))
    return True


def safe_id(value: str | None) -> str | None:
    try:
        return str(UUID(value)) if value else None
    except ValueError:
        return None


async def dead_letter(
    direct: AbstractExchange,
    queue: str,
    reason: str,
    event_id: str | None,
    delivery_id: str | None = None,
    *,
    event_type: str | None = None,
    attempts: int = 0,
) -> None:
    body = json.dumps(
        {
            "schema_version": 1,
            "event_id": event_id,
            "delivery_id": delivery_id,
            "event_type": event_type,
            "consumer": queue,
            "attempts": attempts,
            "error": reason,
            "failed_at": datetime.now(UTC).isoformat(),
        }
    ).encode()
    await publish(direct, f"{queue}.dlq", body, delivery_id or event_id or str(uuid4()))


async def consume_one(
    connections: Connections, channel: AbstractChannel, queue: AbstractQueue, wake: asyncio.Event
) -> bool:
    message = await queue.get(fail=False, timeout=5)
    if message is None:
        return False
    event = decode_event(message.body, message.message_id, message.routing_key or "")
    if isinstance(event, UnknownEvent):
        logger.info("booking_event_skipped", event_id=str(event.event_id))
        await message.ack()
        return True
    accepted = False
    if event is not None:
        async with connections() as db:
            if queue.name == NOTIFICATIONS:
                accepted = await register_event(db, event)
            else:
                accepted = event.event_type == "BookingConfirmed" and await known_event(db, event)
                if accepted:
                    # The transaction which created this event also created the PDF job.
                    wake.set()
    if not accepted:
        await dead_letter(
            channel.default_exchange,
            queue.name,
            "INVALID_OR_UNKNOWN_EVENT",
            safe_id(message.message_id),
            event_type=event.event_type if event is not None else None,
        )
    await message.ack()
    return True


async def relay_dead_letter(connections: Connections, direct: AbstractExchange) -> bool:
    token = uuid4()
    async with connections() as db:
        row = await claim_dead_letter(db, token)
    if row is None:
        return False
    await dead_letter(
        direct,
        NOTIFICATIONS,
        "SMTP_DELIVERY_FAILED",
        str(row["event_id"]),
        str(row["id"]),
        event_type=row["event_type"],
        attempts=row["attempts"],
    )
    async with connections() as db:
        await db.execute(
            """
            UPDATE booking_mail_deliveries SET dlq_published_at=clock_timestamp(),
                lease_token=NULL,lease_until=NULL WHERE id=$1 AND lease_token=$2
            """,
            row["id"],
            token,
        )
    return True


async def run_broker(connections: Connections, url: str, wake: asyncio.Event) -> None:
    while True:
        try:
            async with aio_pika.RobustConnection(
                URL(url), fail_fast=False, reconnect_interval=2
            ) as broker:
                await broker.connect(timeout=5)
                channel = await broker.channel(publisher_confirms=True, on_return_raises=True)
                exchange, notifications, pdf = await declare(channel)
                while True:
                    work = await relay_one(connections, exchange)
                    work |= await consume_one(connections, channel, notifications, wake)
                    work |= await consume_one(connections, channel, pdf, wake)
                    work |= await relay_dead_letter(connections, channel.default_exchange)
                    if not work:
                        await asyncio.sleep(0.5)
        except (AMQPException, InterfaceError, PostgresError, OSError, TimeoutError, RuntimeError):
            logger.warning("booking_broker_unavailable")
            await asyncio.sleep(2)
