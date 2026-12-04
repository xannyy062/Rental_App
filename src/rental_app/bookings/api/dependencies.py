from datetime import UTC, datetime
from uuid import uuid4

from rental_app.bookings.adapters.demo_catalog import DemoListings, DemoUsers
from rental_app.bookings.adapters.in_memory import InMemoryBookingStore
from rental_app.bookings.adapters.notifications import LoggingBookingNotifier
from rental_app.bookings.services.booking_service import BookingService


def create_booking_service() -> BookingService:
    """Assemble a demo booking service with a fresh calendar."""
    return BookingService(
        users=DemoUsers(),
        listings=DemoListings(),
        store=InMemoryBookingStore(),
        clock=lambda: datetime.now(UTC),
        new_id=uuid4,
        notifier=LoggingBookingNotifier(),
    )
