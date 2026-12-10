"""Authenticated booking workflow with an atomic repeat cache."""

import asyncio
import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from uuid import UUID, uuid4

from asyncpg import Connection

from rental_app.bookings.adapters.postgres_booking_store import PostgresBookingStore
from rental_app.bookings.domain.models import Booking
from rental_app.bookings.domain.values import RentalType
from rental_app.bookings.ports import ApprovedListing
from rental_app.bookings.services.booking_service import BookingService, ListingUnavailableError
from rental_app.bookings.v1_storage import (
    ACTOR_LOCK,
    DELETE_EXPIRED_KEY,
    KEY_LOCK,
    READ_KEY,
    SAVE_KEY,
    read_catalog,
)


class BlockedAccountError(ValueError):
    """The account cannot create new bookings."""


class IdempotencyMismatchError(ValueError):
    """This repeat key belongs to a different request."""


@dataclass(frozen=True)
class RequestIntent:
    listing_id: UUID
    start_date: date
    end_date: date
    rental_type: RentalType

    def digest(self) -> str:
        value = f"{self.listing_id}\n{self.start_date}\n{self.end_date}\n{self.rental_type}"
        return sha256(value.encode()).hexdigest()


class TransactionSnapshot:
    def __init__(self, tenant: UUID, listing_id: UUID, listing: ApprovedListing) -> None:
        self.tenant = tenant
        self.listing_id = listing_id
        self.listing = listing

    def exists(self, user_id: UUID) -> bool:
        return user_id == self.tenant

    def get_approved_listing(self, listing_id: UUID) -> ApprovedListing | None:
        return self.listing if listing_id == self.listing_id else None

    def booking_created(self, booking_id: UUID) -> None:
        # The async boundary reports success after the outer transaction commits.
        return None


type Connections = Callable[[], AbstractAsyncContextManager[Connection]]


async def run_domain_booking(
    service: BookingService, action: Callable[[BookingService], Booking]
) -> Booking:
    worker = asyncio.create_task(asyncio.to_thread(action, service))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        # Never release the transaction while its DB worker still owns the connection.
        while not worker.done():
            try:
                await asyncio.wait((worker,))
            except asyncio.CancelledError:
                continue
        if not worker.cancelled():
            worker.exception()
        raise


def safe_response(booking: Booking) -> dict[str, str]:
    return {
        "id": str(booking.id),
        "status": booking.status.value,
        "start_date": booking.period.start_date.isoformat(),
        "end_date": booking.period.end_date.isoformat(),
        "total_price": format(booking.total_price.amount, ".2f"),
        "currency": booking.total_price.currency,
        "deadline_at": booking.deadline_at.isoformat(),
    }


async def reserve(
    connections: Connections, actor_id: UUID, key: str, intent: RequestIntent
) -> tuple[dict[str, str], bool]:
    request_digest = intent.digest()
    async with connections() as connection, connection.transaction():
        if await connection.fetchval(ACTOR_LOCK, actor_id) != "ACTIVE":
            raise BlockedAccountError
        await connection.execute(KEY_LOCK, f"{actor_id}:booking.create:{key}")
        await connection.execute(DELETE_EXPIRED_KEY, actor_id, key)
        existing = await connection.fetchrow(READ_KEY, actor_id, key)
        if existing is not None:
            if existing["request_digest"] != request_digest:
                raise IdempotencyMismatchError
            # This payload was built locally from the positive allowlist in safe_response.
            stored: dict[str, str] = json.loads(existing["response_body"])
            return stored, False

        listing = await read_catalog(connection, intent.listing_id)
        if listing is None:
            raise ListingUnavailableError
        snapshot = TransactionSnapshot(actor_id, intent.listing_id, listing)
        service = BookingService(
            users=snapshot,
            listings=snapshot,
            store=PostgresBookingStore(connection, loop=asyncio.get_running_loop()),
            clock=lambda: datetime.now(UTC),
            new_id=uuid4,
            notifier=snapshot,
        )
        booking = await run_domain_booking(
            service,
            lambda s: s.create_request(
                tenant_id=actor_id,
                listing_id=intent.listing_id,
                start_date=intent.start_date,
                end_date=intent.end_date,
                rental_type=intent.rental_type,
            ),
        )
        created = safe_response(booking)
        await connection.execute(
            SAVE_KEY, uuid4(), actor_id, key, request_digest, booking.id, json.dumps(created)
        )
        return created, True
