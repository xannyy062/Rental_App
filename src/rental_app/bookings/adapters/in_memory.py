from collections.abc import Callable
from threading import Lock

from rental_app.bookings.domain.errors import DatesUnavailable
from rental_app.bookings.domain.models import Booking


class InMemoryBookingStore:
    def __init__(self) -> None:
        self._lock = Lock()
        self._bookings: list[Booking] = []

    def reserve(self, build_booking: Callable[[], Booking]) -> Booking:
        with self._lock:
            booking = build_booking()
            if any(
                saved.blocked_period.conflicts_with(booking.availability_unit_id, booking.period)
                for saved in self._bookings
            ):
                raise DatesUnavailable()
            self._bookings.append(booking)
        return booking

    def snapshot(self) -> tuple[Booking, ...]:
        """Return the currently stored immutable aggregates."""
        with self._lock:
            return tuple(self._bookings)
