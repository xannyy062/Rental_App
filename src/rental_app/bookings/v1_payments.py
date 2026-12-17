"""Booking settlement transactions for the virtual demonstration ledger."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from asyncpg import Connection, Record

from rental_app.booking_events import enqueue_booking_event
from rental_app.bookings.domain.rules import can_cancel
from rental_app.bookings.ports import BookingStoreError
from rental_app.bookings.v1_history import (
    BookingNotFoundError,
    WrongBookingStateError,
)

LOCK_DEAL = """
    SELECT id, status, tenant_id, landlord_id, deadline_at, checkin_at, total_price,
           checked_in_at, start_date, end_date
    FROM bookings WHERE id = $1 AND ($2 = tenant_id OR $2 = landlord_id) FOR UPDATE
"""
LATEST_READY_INITIAL = """
    SELECT EXISTS (
        SELECT FROM rental_agreements AS a
        JOIN LATERAL (
            SELECT v.id FROM contract_versions AS v WHERE v.contract_id = a.id
            ORDER BY v.version_number DESC LIMIT 1
        ) AS v ON TRUE
        JOIN pdf_generations AS p ON p.contract_version_id = v.id
        WHERE a.booking_id = $1 AND p.kind = 'INITIAL' AND p.status = 'READY'
          AND p.local_payload IS NOT NULL AND octet_length(p.local_payload) > 0
    )
"""
GET_OPERATIONS = """
    SELECT id, operation, amount, currency, created_at FROM payment_operations
    WHERE booking_id = $1 ORDER BY created_at, id
"""
ADD_HISTORY = """
    INSERT INTO booking_status_changes
        (id,booking_id,actor_id,old_status,new_status,created_at,reason)
    VALUES ($1,$2,$3,$4,$5,$6,$7)
    RETURNING id, old_status, new_status, created_at, reason
"""


class TenantRequiredError(ValueError):
    """Only the resource tenant may start virtual payment."""


class CancellationReasonRequiredError(ValueError):
    """Ordinary cancellation after confirmation requires a reason."""


@dataclass(frozen=True)
class SettlementResult:
    row: Record
    repeated: bool = False
    expired: bool = False


class BookingPayments:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def lock(self, booking: UUID, actor: UUID) -> Record:
        row = await self.connection.fetchrow(LOCK_DEAL, booking, actor)
        if row is None:
            raise BookingNotFoundError
        return row

    async def operations(
        self, booking: UUID, actor: UUID, allow_moderation: bool = False
    ) -> list[Record]:
        exists = await self.connection.fetchval(
            """
            SELECT EXISTS (
                SELECT FROM bookings AS b WHERE b.id=$1
                  AND ($2 IN (b.tenant_id,b.landlord_id) OR ($3 AND EXISTS (
                    SELECT FROM accounts AS viewer
                    JOIN complaints AS subject ON subject.booking_id=b.id
                    LEFT JOIN moderation_case_decisions AS decision
                        ON decision.complaint_id=subject.id
                    WHERE viewer.id=$2 AND viewer.is_moderator AND viewer.status='ACTIVE'
                      AND decision.id IS NULL
                  )))
            )
            """,
            booking,
            actor,
            allow_moderation,
        )
        if not exists:
            raise BookingNotFoundError
        return await self.connection.fetch(GET_OPERATIONS, booking)

    async def transition(
        self,
        booking: Record,
        new_status: str,
        instant: datetime,
        actor: UUID | None,
        reason: str | None,
    ) -> Record:
        row = await self.connection.fetchrow(
            ADD_HISTORY,
            uuid4(),
            booking["id"],
            actor,
            booking["status"],
            new_status,
            instant,
            reason,
        )
        if row is None:
            raise BookingStoreError("Booking history was not returned")
        if new_status == "CANCELLED" and actor is not None:
            await enqueue_booking_event(
                self.connection, row["id"], booking["id"], "BookingWithdrawn", instant
            )
        return row

    async def full_return(self, booking: UUID, instant: datetime, actor: UUID | None) -> None:
        # Keep the original receipt and, if already paid out, append reversing entries.
        await self.connection.execute(
            """
            INSERT INTO payment_operations
                (id, booking_id, operation, amount, currency, actor_id, created_at)
            SELECT gen_random_uuid(), booking_id,
                CASE operation WHEN 'HOLD' THEN 'REFUND'
                               WHEN 'PAYOUT' THEN 'REVERSE_PAYOUT'
                               ELSE 'REVERSE_COMMISSION' END,
                amount, currency, $2, $3
            FROM payment_operations WHERE booking_id = $1
                AND operation IN ('HOLD','PAYOUT','COMMISSION')
            ON CONFLICT (booking_id, operation) DO NOTHING
            """,
            booking,
            actor,
            instant,
        )

    async def end_without_checkin(
        self,
        booking: Record,
        new_status: str,
        instant: datetime,
        actor: UUID | None,
        reason: str | None,
    ) -> Record:
        if booking["checked_in_at"] is not None:
            raise WrongBookingStateError
        await self.connection.execute(
            "UPDATE bookings SET status = $2 WHERE id = $1", booking["id"], new_status
        )
        changed = await self.connection.fetchval(
            """
            UPDATE blocked_periods SET active = false, released_at = $2
            WHERE booking_id = $1 AND active RETURNING id
            """,
            booking["id"],
            instant,
        )
        if changed is None:
            raise BookingStoreError("Active booking has no reserved period to release")
        if booking["status"] in {"PAID", "SIGNED"}:
            await self.full_return(booking["id"], instant, actor)
        return await self.transition(booking, new_status, instant, actor, reason)

    async def expire(self, booking: Record, instant: datetime) -> Record | None:
        old_status = booking["status"]
        if old_status not in {"PENDING", "CONFIRMED", "PAID"} or instant < booking["deadline_at"]:
            return None
        new_status = "CANCELLED" if old_status == "PAID" else "EXPIRED"
        return await self.end_without_checkin(booking, new_status, instant, None, "deadline")

    async def cancel(self, booking_id: UUID, actor: UUID, reason: str | None) -> SettlementResult:
        async with self.connection.transaction():
            booking = await self.lock(booking_id, actor)
            instant = await self.connection.fetchval("SELECT clock_timestamp()")
            expired = await self.expire(booking, instant)
            if expired is not None:
                return SettlementResult(expired, expired=True)
            if not can_cancel(
                booking["status"],
                is_tenant=actor == booking["tenant_id"],
                instant=instant,
                deadline=booking["deadline_at"],
                checkin=booking["checkin_at"],
            ):
                raise WrongBookingStateError
            if booking["status"] != "PENDING" and reason is None:
                raise CancellationReasonRequiredError
            row = await self.end_without_checkin(booking, "CANCELLED", instant, actor, reason)
            return SettlementResult(row)

    async def pay(
        self,
        booking_id: UUID,
        actor: UUID,
        on_paid: Callable[[Record, datetime], Awaitable[None]],
    ) -> SettlementResult:
        async with self.connection.transaction():
            booking = await self.lock(booking_id, actor)
            if booking["tenant_id"] != actor:
                raise TenantRequiredError
            instant = await self.connection.fetchval("SELECT clock_timestamp()")
            expired = await self.expire(booking, instant)
            if expired is not None:
                return SettlementResult(expired, expired=True)
            if booking["status"] in {"PAID", "SIGNED", "COMPLETED"}:
                existing = await self.connection.fetchrow(
                    """
                    SELECT id, operation, amount, currency, created_at FROM payment_operations
                    WHERE booking_id = $1 AND operation = 'HOLD'
                    """,
                    booking_id,
                )
                if existing is None:
                    raise BookingStoreError("Paid booking has no virtual receipt")
                return SettlementResult(existing, repeated=True)
            if booking["status"] != "CONFIRMED" or not await self.connection.fetchval(
                LATEST_READY_INITIAL, booking_id
            ):
                raise WrongBookingStateError
            receipt = await self.connection.fetchrow(
                """
                INSERT INTO payment_operations (id,booking_id,operation,amount,actor_id,created_at)
                VALUES ($1,$2,'HOLD',$3,$4,$5)
                RETURNING id, operation, amount, currency, created_at
                """,
                uuid4(),
                booking_id,
                booking["total_price"],
                actor,
                instant,
            )
            if receipt is None:
                raise BookingStoreError("The virtual receipt was not returned")
            deadline = min(instant + timedelta(hours=24), booking["checkin_at"])
            await self.connection.execute(
                "UPDATE bookings SET status = 'PAID', deadline_at = $2 WHERE id = $1",
                booking_id,
                deadline,
            )
            await self.transition(booking, "PAID", instant, actor, None)
            await on_paid(booking, instant)
            return SettlementResult(receipt)
