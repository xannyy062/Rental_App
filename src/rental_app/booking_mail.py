"""Durable recipient work and SMTP delivery, independent of booking transactions."""

import asyncio
import random
import smtplib
from email.message import EmailMessage
from uuid import UUID, uuid4

import structlog
from asyncpg import Connection, InterfaceError, PostgresError, Record

from rental_app.booking_events import BookingEvent, known_event
from rental_app.bookings.v1_booking import Connections
from rental_app.config import MAX_SMTP_ATTEMPTS

logger = structlog.get_logger()
LEASE_SECONDS = 45

CLAIM_MAIL = """
    WITH candidate AS (
        SELECT id FROM booking_mail_deliveries WHERE status='PENDING'
          AND next_attempt_at <= clock_timestamp()
          AND (lease_until IS NULL OR lease_until <= clock_timestamp())
        ORDER BY next_attempt_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
    ), claimed AS (
        UPDATE booking_mail_deliveries AS d SET lease_token=$1,
            lease_until=clock_timestamp() + make_interval(secs => $2)
        FROM candidate WHERE d.id=candidate.id
        RETURNING d.*
    )
    SELECT claimed.*, a.email, e.event_type,c.reason,e.aggregate_id AS booking_id
    FROM claimed JOIN accounts AS a ON a.id=claimed.recipient_id
    JOIN outbox_events AS e ON e.id=claimed.event_id
    JOIN booking_status_changes AS c ON c.id=e.id
"""


async def register_event(db: Connection, event: BookingEvent) -> bool:
    """Commit in-app notices and mail work before acknowledging the RabbitMQ delivery."""
    async with db.transaction():
        if not await known_event(db, event):
            return False
        recipients = await db.fetch(
            """
            SELECT recipient.id
            FROM outbox_events AS e JOIN bookings AS b ON b.id=e.aggregate_id
            JOIN booking_status_changes AS c ON c.id=e.id
            CROSS JOIN LATERAL (VALUES(b.tenant_id),(b.landlord_id)) AS recipient(id)
            WHERE e.id=$1 AND (
                (e.event_type='BookingConfirmed' AND recipient.id=b.tenant_id)
                OR (e.event_type='BookingWithdrawn' AND recipient.id IS DISTINCT FROM c.actor_id)
            )
            """,
            event.event_id,
        )
        for recipient in recipients:
            await db.execute(
                """
                INSERT INTO in_app_notifications(id,recipient_id,event_id)
                VALUES ($1,$2,$3) ON CONFLICT (recipient_id,event_id) DO NOTHING
                """,
                uuid4(),
                recipient["id"],
                event.event_id,
            )
            await db.execute(
                """
                INSERT INTO booking_mail_deliveries(id,event_id,recipient_id)
                VALUES ($1,$2,$3) ON CONFLICT (event_id,recipient_id) DO NOTHING
                """,
                uuid4(),
                event.event_id,
                recipient["id"],
            )
        return True


def retry_delay(attempt: int) -> float:
    cap = min(60, 5 * 2 ** (attempt - 1))
    return random.uniform(cap / 2, cap)


def make_message(job: Record) -> EmailMessage:
    recipient = job["email"]
    if recipient.rsplit("@", 1)[-1].lower() not in {"example.net", "example.org", "example.com"}:
        raise ValueError("Local mail is limited to synthetic recipients")
    message = EmailMessage()
    message["From"] = "rental-app@example.net"
    message["To"] = recipient
    message["Message-ID"] = f"<{job['id']}@rental-app.example.net>"
    confirmed = job["event_type"] == "BookingConfirmed"
    message["Subject"] = "Бронь подтверждена" if confirmed else "Бронь отменена"
    text = f"Учебное уведомление. Бронь {job['booking_id']}."
    if not confirmed:
        reason = job["reason"] or "Отзыв заявки"
        text += f"\nПричина: {reason}"  # noqa: RUF001
    message.set_content(text)
    return message


def send_mail(job: Record, host: str, port: int) -> None:
    message = make_message(job)
    with smtplib.SMTP(host, port, timeout=5) as smtp:
        smtp.send_message(message)


async def deliver_one(
    connections: Connections, host: str, port: int, max_attempts: int = MAX_SMTP_ATTEMPTS
) -> bool:
    token = uuid4()
    async with connections() as db:
        job = await db.fetchrow(CLAIM_MAIL, token, LEASE_SECONDS)
    if job is None:
        return False
    state = "DONE"
    try:
        await asyncio.to_thread(send_mail, job, host, port)
    except ValueError:
        state = "DEAD"
    except smtplib.SMTPRecipientsRefused as error:
        temporary = any(400 <= code < 500 for code, _ in error.recipients.values())
        state = "PENDING" if temporary and job["attempts"] + 1 < max_attempts else "DEAD"
    except smtplib.SMTPResponseException as error:
        temporary = 400 <= error.smtp_code < 500
        state = "PENDING" if temporary and job["attempts"] + 1 < max_attempts else "DEAD"
    except (OSError, smtplib.SMTPException):
        state = "DEAD" if job["attempts"] + 1 >= max_attempts else "PENDING"
    async with connections() as db:
        await db.execute(
            """
            UPDATE booking_mail_deliveries SET status=$3,attempts=attempts+1,
                next_attempt_at=clock_timestamp()+make_interval(secs => $4),
                completed_at=CASE WHEN $3='DONE' THEN clock_timestamp() ELSE NULL END,
                lease_token=NULL,lease_until=NULL
            WHERE id=$1 AND lease_token=$2
            """,
            job["id"],
            token,
            state,
            retry_delay(job["attempts"] + 1),
        )
    logger.info("booking_mail_attempt_finished", state=state, event_id=str(job["event_id"]))
    return True


async def run_mail(connections: Connections, host: str, port: int, max_attempts: int) -> None:
    while True:
        try:
            if await deliver_one(connections, host, port, max_attempts):
                continue
        except (PostgresError, InterfaceError, OSError, TimeoutError):
            logger.warning("booking_mail_storage_unavailable")
        await asyncio.sleep(0.5)


async def claim_dead_letter(db: Connection, token: UUID) -> Record | None:
    return await db.fetchrow(
        """
        WITH candidate AS (
            SELECT id FROM booking_mail_deliveries WHERE status='DEAD'
              AND dlq_published_at IS NULL
              AND (lease_until IS NULL OR lease_until<=clock_timestamp())
            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED
        ), claimed AS (
            UPDATE booking_mail_deliveries AS d SET lease_token=$1,
                lease_until=clock_timestamp()+make_interval(secs => $2)
            FROM candidate WHERE d.id=candidate.id RETURNING d.id,d.event_id,d.attempts
        )
        SELECT claimed.*,e.event_type FROM claimed JOIN outbox_events AS e ON e.id=claimed.event_id
        """,
        token,
        LEASE_SECONDS,
    )
