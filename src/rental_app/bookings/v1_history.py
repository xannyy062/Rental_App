"""Persistent booking status changes through a bounded transaction."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from asyncpg import Connection, Record

from rental_app.booking_events import enqueue_booking_event
from rental_app.bookings.ports import BookingStoreError

FIND_PARTICIPANT = """
    SELECT checked_in_at FROM bookings WHERE id = $1 AND ($2 = tenant_id OR $2 = landlord_id)
"""
READ_CHANGES = """
    SELECT id, old_status, new_status, created_at, reason FROM booking_status_changes
    WHERE booking_id = $1 ORDER BY created_at, id
"""
FIND_CHANGE = """
    SELECT c.id, c.old_status, c.new_status, c.created_at, c.reason
    FROM booking_status_changes AS c JOIN bookings AS b ON b.id = c.booking_id
    WHERE b.id = $1 AND c.id = $2 AND ($3 = b.tenant_id OR $3 = b.landlord_id)
"""
LOCK_BOOKING = """
    SELECT status, landlord_id, deadline_at, checkin_at
    FROM bookings WHERE id = $1 AND ($2 = tenant_id OR $2 = landlord_id)
    FOR UPDATE
"""
UPDATE_STATUS = "UPDATE bookings SET status = $2 WHERE id = $1"
CONFIRM_BOOKING = """
    UPDATE bookings SET status = 'CONFIRMED', deadline_at = $3, confirmed_at = $2 WHERE id = $1
"""
ACTIVE_PERIOD = "SELECT id FROM blocked_periods WHERE booking_id = $1 AND active FOR SHARE"
CONTRACT_INPUT = """
    SELECT jsonb_build_object(
        'booking_id', b.id, 'tenant_id', b.tenant_id, 'landlord_id', b.landlord_id,
        'listing_id', b.listing_id, 'listing_version_id', b.listing_version_id,
        'start_date', b.start_date, 'end_date', b.end_date,
        'private_address', version.private_address,
        'tenant_name', tenant.display_name, 'landlord_name', landlord.display_name,
        'checkin_at', b.checkin_at, 'checkout_at', b.checkout_at, 'confirmed_at', b.confirmed_at,
        'total_price', b.total_price::text, 'currency', b.currency, 'terms', b.rental_terms
    )
    FROM bookings AS b JOIN listing_versions AS version ON version.id = b.listing_version_id
    JOIN accounts AS tenant ON tenant.id = b.tenant_id
    JOIN accounts AS landlord ON landlord.id = b.landlord_id
    WHERE b.id = $1
"""
RELEASE_DATES = """
    UPDATE blocked_periods SET active = false, released_at = $2
    WHERE booking_id = $1 AND active RETURNING id
"""
INSERT_CHANGE = """
    INSERT INTO booking_status_changes (
        id, booking_id, actor_id, old_status, new_status, created_at
    )
    VALUES ($1,$2,$3,'PENDING',$4,$5)
    RETURNING id, old_status, new_status, created_at, reason
"""


class BookingNotFoundError(ValueError):
    """Missing or not visible to the acting participant."""


class LandlordRequiredError(ValueError):
    """Only the resource landlord may decide this booking."""


class WrongBookingStateError(ValueError):
    """The booking no longer allows the requested transition."""


@dataclass(frozen=True)
class Transition:
    row: Record
    expired: bool


class BookingHistory:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def read(self, booking_id: UUID, actor_id: UUID) -> tuple[datetime | None, list[Record]]:
        booking = await self.connection.fetchrow(FIND_PARTICIPANT, booking_id, actor_id)
        if booking is None:
            raise BookingNotFoundError
        return booking["checked_in_at"], await self.connection.fetch(READ_CHANGES, booking_id)

    async def change(self, booking_id: UUID, change_id: UUID, actor_id: UUID) -> Record:
        row = await self.connection.fetchrow(FIND_CHANGE, booking_id, change_id, actor_id)
        if row is None:
            raise BookingNotFoundError
        return row

    async def reject(self, booking_id: UUID, actor_id: UUID) -> Transition:
        return await self._decide(booking_id, actor_id, "REJECTED")

    async def confirm(
        self,
        booking_id: UUID,
        actor_id: UUID,
        start_initial: Callable[[UUID, str, datetime], Awaitable[None]],
    ) -> Transition:
        return await self._decide(booking_id, actor_id, "CONFIRMED", start_initial)

    async def _decide(
        self,
        booking_id: UUID,
        actor_id: UUID,
        decision: Literal["CONFIRMED", "REJECTED"],
        start_initial: Callable[[UUID, str, datetime], Awaitable[None]] | None = None,
    ) -> Transition:
        async with self.connection.transaction():
            booking = await self.connection.fetchrow(LOCK_BOOKING, booking_id, actor_id)
            if booking is None:
                raise BookingNotFoundError
            if booking["landlord_id"] != actor_id:
                raise LandlordRequiredError
            if booking["status"] != "PENDING":
                raise WrongBookingStateError

            instant = await self.connection.fetchval("SELECT clock_timestamp()")
            expired = instant >= booking["deadline_at"]
            outcome = "EXPIRED" if expired else decision
            if outcome == "CONFIRMED":
                deadline = min(instant + timedelta(hours=24), booking["checkin_at"])
                if not await self.connection.fetchval(ACTIVE_PERIOD, booking_id):
                    raise BookingStoreError("Pending booking has no active period to retain")
                await self.connection.execute(CONFIRM_BOOKING, booking_id, instant, deadline)
                snapshot = await self.connection.fetchval(CONTRACT_INPUT, booking_id)
                if start_initial is None or not isinstance(snapshot, str):
                    raise BookingStoreError("Confirmed booking cannot initialize its contract")
                await start_initial(booking_id, snapshot, instant)
            else:
                await self.connection.execute(UPDATE_STATUS, booking_id, outcome)
                if not await self.connection.fetchval(RELEASE_DATES, booking_id, instant):
                    raise BookingStoreError("Pending booking has no active period to release")
            row = await self.connection.fetchrow(
                INSERT_CHANGE, uuid4(), booking_id, None if expired else actor_id, outcome, instant
            )
            if row is None:
                raise BookingStoreError("Booking history was not returned")
            if outcome == "CONFIRMED":
                await enqueue_booking_event(
                    self.connection, row["id"], booking_id, "BookingConfirmed", instant
                )
        return Transition(row, expired)
