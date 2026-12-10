import asyncio
from typing import Never
from unittest.mock import Mock

import pytest
from asyncpg import Connection

from rental_app.bookings.adapters.postgres_booking_store import PostgresBookingStore
from rental_app.bookings.ports import BookingStore


@pytest.mark.asyncio
async def test_postgres_store_rejects_call_on_its_event_loop() -> None:
    connection = Mock(spec=Connection)
    store: BookingStore = PostgresBookingStore(connection, loop=asyncio.get_running_loop())

    def build_booking() -> Never:
        pytest.fail("The builder must not run on a rejected call")

    with pytest.raises(RuntimeError, match="requires a worker thread"):
        store.reserve(build_booking)
    connection.transaction.assert_not_called()
