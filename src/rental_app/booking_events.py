"""Versioned booking facts and their transactional outbox."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from asyncpg import Connection
from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, ValidationError

EventType = Literal["BookingConfirmed", "BookingWithdrawn"]
EXCHANGE = "booking.events"
ROUTING = {"BookingConfirmed": "booking.confirmed", "BookingWithdrawn": "booking.withdrawn"}
NOTIFICATIONS = "booking.notifications.v1"
PDF = "booking.pdf.v1"


class UnknownEvent(BaseModel):
    """Common V1 envelope without assumptions about an unrecognized payload."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    schema_version: Literal[1]
    event_id: UUID
    event_type: Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_.-]{0,127}$")]
    occurred_at: AwareDatetime


class BookingEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    event_id: UUID
    event_type: EventType
    occurred_at: AwareDatetime
    booking_id: UUID
    listing_id: UUID
    availability_unit_id: UUID

    @property
    def routing_key(self) -> str:
        return ROUTING[self.event_type]


EVENT_FIELDS = """
    id AS event_id,event_type,occurred_at,aggregate_id AS booking_id,
    listing_id,availability_unit_id
"""


async def enqueue_booking_event(
    db: Connection, change_id: UUID, booking_id: UUID, kind: EventType, instant: datetime
) -> None:
    """Called by the transition owner inside its transaction."""
    await db.execute(
        """
        INSERT INTO outbox_events
            (id,event_type,aggregate_id,listing_id,availability_unit_id,occurred_at)
        SELECT $1,$2,id,listing_id,availability_unit_id,$4 FROM bookings WHERE id=$3
        """,
        change_id,
        kind,
        booking_id,
        instant,
    )


def decode_event(
    body: bytes, message_id: str | None, routing_key: str
) -> BookingEvent | UnknownEvent | None:
    try:
        envelope = UnknownEvent.model_validate_json(body, strict=True)
        if message_id != str(envelope.event_id) or not routing_key:
            return None
        if envelope.event_type not in ROUTING:
            return envelope
        event = BookingEvent.model_validate_json(body, strict=True)
    except ValidationError:
        return None
    if event.model_fields_set != set(BookingEvent.model_fields):
        return None
    return event if str(event.event_id) == message_id and event.routing_key == routing_key else None


async def known_event(db: Connection, event: BookingEvent) -> bool:
    row = await db.fetchrow(f"SELECT {EVENT_FIELDS} FROM outbox_events WHERE id=$1", event.event_id)
    return row is not None and BookingEvent.model_validate(dict(row)) == event
