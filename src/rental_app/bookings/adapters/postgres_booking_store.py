from collections.abc import Callable

from rental_app.bookings.domain.models import Booking
from rental_app.bookings.ports import BookingStore


class PostgresBookingStore(BookingStore):
    """Placeholder for the transactional PostgreSQL adapter planned for M09."""

    def reserve(self, build_booking: Callable[[], Booking]) -> Booking:
        raise NotImplementedError("PostgreSQL booking storage is deferred until M09")
