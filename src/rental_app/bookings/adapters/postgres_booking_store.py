import asyncio
import json
from collections.abc import Callable

from asyncpg import Connection, ExclusionViolationError, InterfaceError, PostgresError

from rental_app.bookings.domain.errors import DatesUnavailable
from rental_app.bookings.domain.models import Booking
from rental_app.bookings.ports import BookingStore, BookingStoreError

# Serialize reservations for one calendar before concurrent GiST inserts can deadlock.
# NO KEY UPDATE does not conflict with the foreign keys' KEY SHARE locks.
LOCK_UNIT = "SELECT id FROM rental_units WHERE id = $1 FOR NO KEY UPDATE"

INSERT_BOOKING = """
INSERT INTO bookings (
    id, listing_id, listing_version_id, availability_unit_id, tenant_id, landlord_id,
    start_date, end_date, status, total_price, currency, rental_terms, rental_tariff_id,
    deadline_at, checkin_at, checkout_at, created_at, confirmed_at, checked_in_at
)
VALUES (
    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12,
    (SELECT id FROM rental_tariffs WHERE listing_version_id = $3 AND rental_type = $13),
    $14, $15, $16, $17, $18, $19
)
"""

INSERT_BLOCK = """
INSERT INTO blocked_periods (id, booking_id, availability_unit_id, period, active)
VALUES ($1, $2, $3, daterange($4, $5, '[)'), $6)
"""


class PostgresBookingStore(BookingStore):
    """Reserve through a synchronous port on an externally managed asyncpg connection.

    Lend the store a connection for one operation at a time. Call the port from
    a worker thread while the event loop that owns the connection is running.
    """

    def __init__(self, connection: Connection, *, loop: asyncio.AbstractEventLoop) -> None:
        self._connection = connection
        self._loop = loop

    def reserve(self, build_booking: Callable[[], Booking]) -> Booking:
        try:
            caller_loop = asyncio.get_running_loop()
        except RuntimeError:
            caller_loop = None
        if caller_loop is not None or not self._loop.is_running():
            raise RuntimeError("BookingStore requires a worker thread and a running database loop")
        return asyncio.run_coroutine_threadsafe(self._reserve(build_booking), self._loop).result()

    async def _reserve(self, build_booking: Callable[[], Booking]) -> Booking:
        try:
            # asyncpg uses a savepoint here when the caller already owns a transaction.
            async with self._connection.transaction():
                booking = build_booking()
                await self._connection.fetchval(LOCK_UNIT, booking.availability_unit_id)
                terms = booking.rental_terms
                snapshot = json.dumps(
                    {
                        "rental_type": terms.rental_type,
                        "rate": str(terms.rate.amount),
                        "currency": terms.rate.currency,
                        "terms": terms.terms,
                    }
                )
                await self._connection.execute(
                    INSERT_BOOKING,
                    booking.id,
                    booking.listing_id,
                    booking.listing_version_id,
                    booking.availability_unit_id,
                    booking.tenant_id,
                    booking.landlord_id,
                    booking.period.start_date,
                    booking.period.end_date,
                    booking.status.value,
                    booking.total_price.amount,
                    booking.total_price.currency,
                    snapshot,
                    terms.rental_type,
                    booking.deadline_at,
                    booking.checkin_at,
                    booking.checkout_at,
                    booking.created_at,
                    booking.confirmed_at,
                    booking.checked_in_at,
                )
                block = booking.blocked_period
                await self._connection.execute(
                    INSERT_BLOCK,
                    block.id,
                    block.booking_id,
                    block.availability_unit_id,
                    block.period.start_date,
                    block.period.end_date,
                    block.active,
                )
        except PostgresError as error:
            if (
                isinstance(error, ExclusionViolationError)
                and error.constraint_name == "blocked_periods_no_overlap"
            ):
                raise DatesUnavailable() from None
            raise BookingStoreError("Unable to persist the booking") from None
        except (InterfaceError, OSError):
            raise BookingStoreError("Unable to persist the booking") from None
        return booking
