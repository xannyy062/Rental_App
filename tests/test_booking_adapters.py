from typing import Never

import pytest

from rental_app.bookings.adapters.postgres_booking_store import PostgresBookingStore
from rental_app.bookings.ports import BookingStore


def test_postgres_placeholder_rejects_reservation_before_invoking_builder() -> None:
    store: BookingStore = PostgresBookingStore()

    def build_booking() -> Never:
        pytest.fail("The placeholder must not build a booking")

    with pytest.raises(NotImplementedError, match="M09"):
        store.reserve(build_booking)
