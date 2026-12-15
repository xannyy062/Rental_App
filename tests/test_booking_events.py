from datetime import UTC, datetime
from uuid import uuid4

import pytest

from rental_app.booking_events import BookingEvent, decode_event
from rental_app.booking_mail import retry_delay


@pytest.fixture
def event() -> BookingEvent:
    return BookingEvent(
        event_id=uuid4(),
        occurred_at=datetime.now(UTC),
        event_type="BookingConfirmed",
        booking_id=uuid4(),
        listing_id=uuid4(),
        availability_unit_id=uuid4(),
    )


def test_event_wire_contract(event: BookingEvent) -> None:
    body = event.model_dump_json().encode()
    assert decode_event(body, str(event.event_id), "booking.confirmed") == event
    assert b"reason" not in body
    assert decode_event(body, str(event.event_id), "booking.withdrawn") is None
    assert decode_event(body, str(uuid4()), "booking.confirmed") is None
    assert decode_event(body, None, "booking.confirmed") is None


def test_invalid_event_does_not_enter_the_ledger(event: BookingEvent) -> None:
    identifier = str(event.event_id)
    assert decode_event(b"broken", identifier, event.routing_key) is None
    extended = event.model_dump_json()[:-1] + ',"email":"private@example.net"}'
    assert decode_event(extended.encode(), identifier, event.routing_key) is None
    missing = event.model_dump_json(exclude={"schema_version"}).encode()
    assert decode_event(missing, identifier, event.routing_key) is None


@pytest.mark.parametrize("attempt", [1, 2, 3, 4])
def test_retry_delay_is_bounded(attempt: int) -> None:
    assert 0.5 <= retry_delay(attempt) <= min(60, 5 * 2 ** (attempt - 1))
