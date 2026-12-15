"""Worker, AMQP and SMTP adapter behavior at their external boundaries."""

import asyncio
import json
import smtplib
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import aio_pika
import pytest
from pamqp.commands import Basic

from rental_app import booking_broker, booking_mail, worker
from rental_app.booking_events import EXCHANGE, NOTIFICATIONS, PDF, ROUTING

RABBIT_URL = "amqp://localhost/"


@pytest.mark.asyncio
async def test_publish_requires_confirm_and_declares_independent_durable_queues() -> None:
    exchange = AsyncMock()
    exchange.publish.return_value = Basic.Ack(delivery_tag=1)
    queues = {name: AsyncMock() for name in (NOTIFICATIONS, PDF)}
    channel = AsyncMock()
    channel.declare_exchange.return_value = exchange
    channel.declare_queue.side_effect = lambda name, **kwargs: queues.get(name, AsyncMock())

    declared = await booking_broker.declare(channel)
    assert declared == (exchange, queues[NOTIFICATIONS], queues[PDF])
    channel.declare_exchange.assert_awaited_once_with(
        EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True
    )
    assert [(call.args[0], call.kwargs) for call in channel.declare_queue.await_args_list] == [
        (name, {"durable": True})
        for name in (NOTIFICATIONS, PDF, f"{NOTIFICATIONS}.dlq", f"{PDF}.dlq")
    ]
    assert [call.kwargs["routing_key"] for call in queues[NOTIFICATIONS].bind.await_args_list] == (
        list(ROUTING.values())
    )
    queues[PDF].bind.assert_awaited_once_with(exchange, routing_key=ROUTING["BookingConfirmed"])

    event_id = str(uuid4())
    await booking_broker.publish(exchange, "booking.confirmed", b"{}", event_id)
    message = exchange.publish.await_args.args[0]
    assert message.body == b"{}"
    assert message.message_id == event_id
    assert message.content_type == "application/json"
    assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT
    assert exchange.publish.await_args.kwargs == {
        "routing_key": "booking.confirmed",
        "mandatory": True,
        "timeout": 5,
    }
    exchange.publish.return_value = Basic.Nack(delivery_tag=2)
    with pytest.raises(RuntimeError, match="did not confirm"):
        await booking_broker.publish(exchange, "booking.confirmed", b"{}", event_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("corrupted", [False, True])
async def test_unknown_event_is_acked_but_a_damaged_envelope_goes_to_dlq(
    monkeypatch: pytest.MonkeyPatch, corrupted: bool
) -> None:
    event_id = str(uuid4())
    payload = {
        "schema_version": 1,
        "event_id": event_id,
        "event_type": "BookingExtended",
        "occurred_at": "not-a-timestamp" if corrupted else datetime.now(UTC).isoformat(),
    }
    message = SimpleNamespace(
        body=json.dumps(payload).encode(),
        message_id=event_id,
        routing_key="booking.extended",
        ack=AsyncMock(),
    )
    queue = SimpleNamespace(name=NOTIFICATIONS, get=AsyncMock(return_value=message))
    channel = SimpleNamespace(default_exchange=AsyncMock())
    connections = MagicMock()
    dead = AsyncMock()
    monkeypatch.setattr(booking_broker, "dead_letter", dead)
    wake = asyncio.Event()
    assert await booking_broker.consume_one(connections, channel, queue, wake)
    message.ack.assert_awaited_once()
    connections.assert_not_called()
    assert not wake.is_set()
    if corrupted:
        dead.assert_awaited_once_with(
            channel.default_exchange,
            NOTIFICATIONS,
            "INVALID_OR_UNKNOWN_EVENT",
            event_id,
            event_type=None,
        )
    else:
        dead.assert_not_awaited()


@pytest.mark.asyncio
async def test_rabbit_idle_loop_and_reconnection(monkeypatch: pytest.MonkeyPatch) -> None:
    channel = AsyncMock()
    channel.default_exchange = AsyncMock()
    rabbit = AsyncMock()
    rabbit.__aenter__.return_value = rabbit
    rabbit.channel.return_value = channel
    rabbit.connect.side_effect = [OSError("offline"), None]
    factory = MagicMock(return_value=rabbit)
    monkeypatch.setattr(booking_broker.aio_pika, "RobustConnection", factory)
    exchange, notifications, pdf = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(
        booking_broker, "declare", AsyncMock(return_value=(exchange, notifications, pdf))
    )
    relay = AsyncMock(side_effect=[True, False])
    consume = AsyncMock(return_value=False)
    dead = AsyncMock(return_value=False)
    monkeypatch.setattr(booking_broker, "relay_one", relay)
    monkeypatch.setattr(booking_broker, "consume_one", consume)
    monkeypatch.setattr(booking_broker, "relay_dead_letter", dead)
    pause = AsyncMock(side_effect=[None, asyncio.CancelledError()])
    monkeypatch.setattr(booking_broker.asyncio, "sleep", pause)

    connections, wake = MagicMock(), asyncio.Event()
    with pytest.raises(asyncio.CancelledError):
        await booking_broker.run_broker(connections, RABBIT_URL, wake)
    assert [call.args for call in pause.await_args_list] == [(2,), (0.5,)]
    assert rabbit.connect.await_count == 2
    assert rabbit.__aexit__.await_count == 2
    rabbit.channel.assert_awaited_once_with(publisher_confirms=True, on_return_raises=True)
    assert relay.await_count == 2
    assert [call.args[2] for call in consume.await_args_list] == [
        notifications,
        pdf,
        notifications,
        pdf,
    ]
    assert dead.await_count == 2


@pytest.mark.asyncio
async def test_mail_loop_recovers_storage_failure_and_sleeps_only_when_idle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivery = AsyncMock(side_effect=[OSError("offline"), True, False])
    pause = AsyncMock(side_effect=[None, asyncio.CancelledError()])
    monkeypatch.setattr(booking_mail, "deliver_one", delivery)
    monkeypatch.setattr(booking_mail.asyncio, "sleep", pause)
    connections = MagicMock()
    with pytest.raises(asyncio.CancelledError):
        await booking_mail.run_mail(connections, "mailpit", 1025, 3)
    assert delivery.await_count == 3
    delivery.assert_awaited_with(connections, "mailpit", 1025, 3)
    assert [call.args for call in pause.await_args_list] == [(0.5,), (0.5,)]


@pytest.mark.parametrize(
    ("failure", "attempts", "limit", "state"),
    [
        (None, 0, 4, "DONE"),
        (ValueError("invalid recipient"), 0, 4, "DEAD"),
        (smtplib.SMTPRecipientsRefused({"tenant@example.net": (450, b"later")}), 0, 4, "PENDING"),
        (smtplib.SMTPRecipientsRefused({"tenant@example.net": (550, b"no")}), 0, 4, "DEAD"),
        (smtplib.SMTPRecipientsRefused({"tenant@example.net": (450, b"later")}), 3, 4, "DEAD"),
        (smtplib.SMTPDataError(451, b"later"), 0, 4, "PENDING"),
        (smtplib.SMTPDataError(550, b"no"), 0, 4, "DEAD"),
        (smtplib.SMTPDataError(451, b"later"), 1, 2, "DEAD"),
        (OSError("offline"), 0, 4, "PENDING"),
        (smtplib.SMTPServerDisconnected("offline"), 3, 4, "DEAD"),
    ],
)
@pytest.mark.asyncio
async def test_delivery_classifies_smtp_and_fences_leased_update(
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception | None,
    attempts: int,
    limit: int,
    state: str,
) -> None:
    job = {"id": uuid4(), "event_id": uuid4(), "attempts": attempts}
    db = AsyncMock()
    db.fetchrow.return_value = job

    @asynccontextmanager
    async def connections():
        yield db

    send = MagicMock(side_effect=failure)
    monkeypatch.setattr(booking_mail, "send_mail", send)
    assert await booking_mail.deliver_one(connections, "mailpit", 1025, limit)
    send.assert_called_once_with(job, "mailpit", 1025)
    _, token, seconds = db.fetchrow.await_args.args
    assert seconds == booking_mail.LEASE_SECONDS
    _, identifier, updated_token, actual_state, delay = db.execute.await_args.args
    assert (identifier, updated_token, actual_state) == (job["id"], token, state)
    assert 0.5 <= delay <= min(60, 5 * 2**attempts)


def test_smtp_message_uses_only_synthetic_recipient_and_persisted_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    smtp = MagicMock()
    session = smtp.return_value.__enter__.return_value
    monkeypatch.setattr(booking_mail.smtplib, "SMTP", smtp)
    job = {
        "id": uuid4(),
        "email": "tenant@example.net",
        "event_type": "BookingWithdrawn",
        "booking_id": uuid4(),
        "reason": "Synthetic recorded reason",
    }
    booking_mail.send_mail(job, "mailpit", 1025)
    smtp.assert_called_once_with("mailpit", 1025, timeout=5)
    message = session.send_message.call_args.args[0]
    assert message["To"] == job["email"]
    assert message["Message-ID"] == f"<{job['id']}@rental-app.example.net>"
    assert job["reason"] in message.get_content()
    assert str(job["booking_id"]) in message.get_content()
    missing_reason = booking_mail.make_message({**job, "reason": None})
    assert missing_reason.get_content() != message.get_content()
    confirmed = booking_mail.make_message({**job, "event_type": "BookingConfirmed"})
    assert job["reason"] not in confirmed.get_content()
    with pytest.raises(ValueError, match="synthetic recipients"):
        booking_mail.send_mail({**job, "email": "person@example.invalid"}, "mailpit", 1025)
    assert smtp.call_count == 1


@pytest.mark.asyncio
async def test_worker_starts_components_and_stops_on_sigterm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/rental_test")
    monkeypatch.setenv("RABBITMQ_URL", RABBIT_URL)
    monkeypatch.setenv("SMTP_MAX_ATTEMPTS", "3")
    callback = MagicMock()
    monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", callback)
    pool = MagicMock()
    connection = object()
    closed = False

    @asynccontextmanager
    async def acquire(*, timeout: int):
        assert timeout == 5
        yield connection

    pool.acquire.side_effect = acquire

    @asynccontextmanager
    async def create_pool(dsn: str, **kwargs: object):
        nonlocal closed
        assert dsn == "postgresql://localhost/rental_test"
        assert kwargs["max_size"] == 5
        try:
            yield pool
        finally:
            closed = True

    monkeypatch.setattr(worker.asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(worker, "configure_logging", MagicMock())
    font = object()
    monkeypatch.setattr(worker, "resolve_font", MagicMock(return_value=font))
    started, stopped = set(), set()

    async def component(name, connections, *args, **kwargs):
        async with connections() as db:
            assert db is connection
        if name == "mail":
            assert args == ("mailpit", 1025, 3)
        elif name == "broker":
            assert args[0] == RABBIT_URL
        else:
            assert args == (font,) and isinstance(kwargs["wake"], asyncio.Event)
        started.add(name)
        if len(started) == 3:
            callback.call_args.args[1]()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.add(name)

    monkeypatch.setattr(worker, "run_broker", lambda *a, **kw: component("broker", *a, **kw))
    monkeypatch.setattr(worker, "run_mail", lambda *a, **kw: component("mail", *a, **kw))
    monkeypatch.setattr(worker, "run_worker", lambda *a, **kw: component("pdf", *a, **kw))
    await asyncio.wait_for(worker.main(), timeout=5)
    assert started == stopped == {"broker", "mail", "pdf"}
    assert closed


@pytest.mark.asyncio
async def test_worker_requires_broker_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/rental_test")
    monkeypatch.setattr(worker, "configure_logging", MagicMock())
    with pytest.raises(RuntimeError, match="RABBITMQ_URL"):
        await worker.main()


@pytest.mark.asyncio
async def test_invalid_message_goes_to_dlq_before_ack(monkeypatch: pytest.MonkeyPatch) -> None:
    channel = SimpleNamespace(default_exchange=AsyncMock())
    queue = SimpleNamespace(name=PDF, get=AsyncMock(return_value=None))
    connections = MagicMock()
    wake = asyncio.Event()
    assert not await booking_broker.consume_one(connections, channel, queue, wake)
    message = SimpleNamespace(
        body=b"private data", message_id="bad-id", routing_key=None, ack=AsyncMock()
    )
    queue.get.return_value = message
    channel.default_exchange.publish.return_value = Basic.Nack(delivery_tag=1)
    with pytest.raises(RuntimeError, match="did not confirm"):
        await booking_broker.consume_one(connections, channel, queue, wake)
    message.ack.assert_not_awaited()
    channel.default_exchange.publish.return_value = Basic.Ack(delivery_tag=2)
    assert await booking_broker.consume_one(connections, channel, queue, wake)
    packet = channel.default_exchange.publish.await_args.args[0]
    assert b"private data" not in packet.body
    assert b'"event_id": null' in packet.body
    message.ack.assert_awaited_once()
    assert not wake.is_set()
