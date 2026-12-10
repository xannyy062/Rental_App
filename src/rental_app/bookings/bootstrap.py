import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

from asyncpg import Connection, Pool

from rental_app.bookings.adapters.demo_catalog import DemoListings, DemoUsers
from rental_app.bookings.adapters.in_memory import InMemoryBookingStore
from rental_app.bookings.adapters.notifications import LoggingBookingNotifier
from rental_app.bookings.adapters.postgres_booking_store import PostgresBookingStore
from rental_app.bookings.domain.models import Booking
from rental_app.bookings.ports import BookingStore
from rental_app.bookings.services.booking_service import BookingService


def create_booking_service(store: BookingStore | None = None) -> BookingService:
    """Assemble the training scenario with the selected calendar."""
    return BookingService(
        users=DemoUsers(),
        listings=DemoListings(),
        store=InMemoryBookingStore() if store is None else store,
        clock=lambda: datetime.now(UTC),
        new_id=uuid4,
        notifier=LoggingBookingNotifier(),
    )


async def run_postgres_booking(
    pool: Pool, operation: Callable[[BookingService], Booking]
) -> Booking:
    async with pool.acquire() as connection:
        # A pooled proxy delegates the Connection methods used by the store.
        store = PostgresBookingStore(cast(Connection, connection), loop=asyncio.get_running_loop())
        service = create_booking_service(store)
        worker = asyncio.create_task(asyncio.to_thread(operation, service))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            # Cancelling the request cannot stop the worker or release its connection.
            while not worker.done():
                try:
                    await asyncio.wait((worker,))
                except asyncio.CancelledError:
                    continue
            if not worker.cancelled():
                worker.exception()
            raise
