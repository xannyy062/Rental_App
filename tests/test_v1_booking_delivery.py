"""In-process relay and consumer integration against the migrated PostgreSQL fixture."""

import asyncio
import json
import smtplib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import asyncpg
import pytest
from fastapi.testclient import TestClient
from pamqp.commands import Basic
from test_v1_accounts import REGISTRATION, ROOT, accounts_client

from rental_app import booking_broker, booking_mail
from rental_app.booking_events import NOTIFICATIONS, PDF, BookingEvent

__all__ = ["accounts_client"]


def test_relay_consumers_and_mail_lease_against_postgres(
    accounts_client: tuple[str, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    dsn, client = accounts_client

    @asynccontextmanager
    async def connections() -> AsyncIterator[asyncpg.Connection]:
        connection = await asyncpg.connect(dsn)
        try:
            yield connection
        finally:
            await connection.close()

    async def execute(sql: str, *args: object) -> None:
        async with connections() as db:
            await db.execute(sql, *args)

    async def scalar(sql: str, *args: object):
        async with connections() as db:
            return await db.fetchval(sql, *args)

    async def prepare() -> None:
        await execute((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8"))

    asyncio.run(prepare())
    tenant_email, owner_email = "worker-renter@example.net", "worker-owner@example.net"
    assert (
        client.post("/v1/accounts", json={**REGISTRATION, "email": tenant_email}).status_code == 201
    )
    asyncio.run(
        execute(
            """
        UPDATE accounts SET email=$1, password_hash=(
            SELECT password_hash FROM accounts WHERE email=$2
        ) WHERE id='00000000-0000-4000-8000-000000000002'
        """,
            owner_email,
            tenant_email,
        )
    )

    def login(email: str) -> dict[str, str]:
        result = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert result.status_code == 200
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    tenant, owner = login(tenant_email), login(owner_email)
    start = datetime.now(UTC).date() + timedelta(days=10)
    booked = client.post(
        "/v1/bookings",
        headers={**tenant, "Idempotency-Key": "worker-pipeline"},
        json={
            "listing_id": "00000000-0000-4000-8000-000000000101",
            "rental_type": "daily",
            "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=2)).isoformat(),
        },
    )
    assert booked.status_code == 201
    route = booked.headers["Location"]

    exchange, direct = AsyncMock(), AsyncMock()
    exchange.publish.return_value = Basic.Ack(delivery_tag=1)
    direct.publish.return_value = Basic.Ack(delivery_tag=1)
    channel = SimpleNamespace(default_exchange=direct)
    wake = asyncio.Event()

    async def deliver_to(queue_name: str, event: BookingEvent) -> AsyncMock:
        message = SimpleNamespace(
            body=event.model_dump_json().encode(),
            message_id=str(event.event_id),
            routing_key=event.routing_key,
            ack=AsyncMock(),
        )
        queue = SimpleNamespace(name=queue_name, get=AsyncMock(return_value=message))
        assert await booking_broker.consume_one(connections, channel, queue, wake)
        message.ack.assert_awaited_once()
        return message.ack

    def published() -> BookingEvent:
        packet = exchange.publish.await_args.args[0]
        return BookingEvent.model_validate_json(packet.body)

    async def confirmed_pipeline() -> None:
        assert not await booking_broker.relay_one(connections, exchange)
        assert not await booking_mail.deliver_one(connections, "mailpit", 1025)
        assert not await booking_broker.relay_dead_letter(connections, direct)
        assert client.post(f"{route}/confirmation", headers=owner).status_code == 201

        # Failed confirms cannot mark an outbox message as published.
        exchange.publish.return_value = Basic.Nack(delivery_tag=1)
        with pytest.raises(RuntimeError, match="did not confirm"):
            await booking_broker.relay_one(connections, exchange)
        assert (
            await scalar(
                "SELECT count(*) FROM outbox_events WHERE published_at IS NULL "
                "AND lease_token IS NULL AND next_attempt_at>clock_timestamp()"
            )
            == 1
        )
        assert not await booking_broker.relay_one(connections, exchange)
        await execute("UPDATE outbox_events SET next_attempt_at=clock_timestamp()")
        exchange.publish.return_value = Basic.Ack(delivery_tag=2)
        assert await booking_broker.relay_one(connections, exchange)
        event = published()
        assert event.event_type == "BookingConfirmed"
        assert await scalar(
            "SELECT published_at IS NOT NULL FROM outbox_events WHERE id=$1", event.event_id
        )

        # Two RabbitMQ deliveries of the same fact retain one in-app and mail task.
        await deliver_to(NOTIFICATIONS, event)
        await deliver_to(NOTIFICATIONS, event)
        assert (
            await scalar(
                "SELECT count(*) FROM in_app_notifications WHERE event_id=$1", event.event_id
            )
            == 1
        )
        assert (
            await scalar(
                "SELECT count(*) FROM booking_mail_deliveries WHERE event_id=$1", event.event_id
            )
            == 1
        )
        await deliver_to(PDF, event)
        assert wake.is_set()

        # A changed payload with the same id is untrusted, even with valid JSON.
        altered = event.model_copy(update={"listing_id": event.booking_id})
        await deliver_to(NOTIFICATIONS, altered)
        packet = direct.publish.await_args.args[0]
        assert json.loads(packet.body)["error"] == "INVALID_OR_UNKNOWN_EVENT"
        assert await scalar("SELECT count(*) FROM booking_mail_deliveries") == 1

        smtp = MagicMock()
        monkeypatch.setattr(booking_mail.smtplib, "SMTP", smtp)
        session = smtp.return_value.__enter__.return_value
        session.send_message.side_effect = smtplib.SMTPDataError(451, b"temporary")
        assert await booking_mail.deliver_one(connections, "mailpit", 1025)
        assert await scalar("SELECT status FROM booking_mail_deliveries") == "PENDING"
        assert await scalar("SELECT attempts FROM booking_mail_deliveries") == 1
        await execute("UPDATE booking_mail_deliveries SET next_attempt_at=clock_timestamp()")
        session.send_message.side_effect = None
        assert await booking_mail.deliver_one(connections, "mailpit", 1025)
        assert await scalar("SELECT status FROM booking_mail_deliveries") == "DONE"
        assert await scalar("SELECT attempts FROM booking_mail_deliveries") == 2
        message = session.send_message.call_args.args[0]
        assert message["To"] == tenant_email
        assert not await booking_mail.deliver_one(connections, "mailpit", 1025)

        # A second event fails permanently and its DLQ publication is fenced by its own lease.
        cancelled = client.post(
            f"{route}/cancellation", headers=owner, json={"reason": "Synthetic cancellation"}
        )
        assert cancelled.status_code == 201
        assert await booking_broker.relay_one(connections, exchange)
        withdrew = published()
        assert withdrew.event_type == "BookingWithdrawn"
        wake.clear()
        await deliver_to(PDF, withdrew)
        assert not wake.is_set()
        await deliver_to(NOTIFICATIONS, withdrew)
        session.send_message.side_effect = smtplib.SMTPDataError(550, b"permanent")
        assert await booking_mail.deliver_one(connections, "mailpit", 1025)
        assert (
            await scalar(
                "SELECT status FROM booking_mail_deliveries WHERE event_id=$1", withdrew.event_id
            )
            == "DEAD"
        )
        message = session.send_message.call_args.args[0]
        assert "Synthetic cancellation" in message.get_content()
        direct.publish.return_value = Basic.Nack(delivery_tag=3)
        with pytest.raises(RuntimeError, match="did not confirm"):
            await booking_broker.relay_dead_letter(connections, direct)
        assert not await booking_broker.relay_dead_letter(connections, direct)
        assert await scalar(
            "SELECT dlq_published_at IS NULL FROM booking_mail_deliveries WHERE event_id=$1",
            withdrew.event_id,
        )
        await execute(
            "UPDATE booking_mail_deliveries SET lease_until=clock_timestamp() WHERE status='DEAD'"
        )
        direct.publish.return_value = Basic.Ack(delivery_tag=4)
        assert await booking_broker.relay_dead_letter(connections, direct)
        assert not await booking_broker.relay_dead_letter(connections, direct)
        failure = json.loads(direct.publish.await_args.args[0].body)
        assert failure["event_id"] == str(withdrew.event_id)
        assert failure["attempts"] == 1 and failure["error"] == "SMTP_DELIVERY_FAILED"
        assert "Synthetic cancellation" not in json.dumps(failure)
        assert tenant_email not in json.dumps(failure)
        assert await scalar(
            "SELECT dlq_published_at IS NOT NULL FROM booking_mail_deliveries WHERE event_id=$1",
            withdrew.event_id,
        )

    asyncio.run(confirmed_pipeline())
