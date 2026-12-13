import asyncio
import json
import os
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from testcontainers.community.postgres import PostgresContainer

from rental_app.bookings.adapters.postgres_booking_store import PostgresBookingStore
from rental_app.bookings.domain.errors import DatesUnavailable
from rental_app.bookings.domain.models import Booking, RentalTerms
from rental_app.bookings.domain.values import DateRange, Money, RentalType
from rental_app.bookings.ports import BookingStore, BookingStoreError

ROOT = Path(__file__).resolve().parents[1]
DISABLED_HASH = "$argon2id$v=19$m=32768,t=3,p=2$AAAAAAAAAAAAAAAAAAAAAA$" + "A" * 43
START = date(2030, 2, 1)
BOUNDARY = date(2030, 3, 2)
END = date(2030, 4, 3)
CREATED_AT = datetime(2030, 1, 31, 10, 15, 0, 123456, tzinfo=UTC)
RATE = Decimal("1250.05")


@pytest.fixture(scope="module")
def booking_database() -> Iterator[str]:
    if os.getenv("RUN_POSTGRES_TESTS") != "1":
        pytest.skip("Set RUN_POSTGRES_TESTS=1 to start a disposable PostgreSQL 17 container")

    with PostgresContainer(
        "postgres:17.12-alpine3.24",
        username="rental",
        password=uuid4().hex,
        dbname="rental_booking_store_test",
        driver=None,
    ) as postgres:
        dsn = postgres.get_connection_url()
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("DATABASE_URL", dsn)
            command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        yield dsn


@dataclass(frozen=True)
class ListingSeed:
    unit_id: UUID
    listing_id: UUID
    version_id: UUID
    landlord_id: UUID
    tenant_id: UUID
    daily_tariff_id: UUID

    def booking(
        self,
        start: date = START,
        end: date = BOUNDARY,
        rental_type: RentalType = "daily",
        *,
        block_id: UUID | None = None,
    ) -> Booking:
        return Booking(
            id=uuid4(),
            tenant_id=self.tenant_id,
            landlord_id=self.landlord_id,
            listing_id=self.listing_id,
            availability_unit_id=self.unit_id,
            rental_terms=RentalTerms(
                self.version_id,
                DateRange(start, end),
                rental_type,
                Money(RATE),
                "Тихий час после 22:00",
            ),
            created_at=CREATED_AT,
            blocked_period_id=block_id or uuid4(),
        )


async def insert_listing(connection: asyncpg.Connection) -> ListingSeed:
    landlord, tenant, unit, listing, version, daily, monthly = (uuid4() for _ in range(7))
    async with connection.transaction():
        await connection.executemany(
            """
            INSERT INTO accounts (id, email, phone, display_name, password_hash, status)
            VALUES ($1, $2, 'demo', 'Demo account', $3, 'ACTIVE')
            """,
            [(account, f"{account}@example.test", DISABLED_HASH) for account in (landlord, tenant)],
        )
        await connection.execute(
            """
            INSERT INTO rental_units
                (id, landlord_id, city, street, building, apartment, normalized_address)
            VALUES ($1, $2, 'Omsk', 'Demo', '1', '1', $3)
            """,
            unit,
            landlord,
            f"omsk|demo|1|1|{unit}",
        )
        await connection.execute(
            """
            INSERT INTO listings (id, availability_unit_id, landlord_id, visibility)
            VALUES ($1, $2, $3, 'PUBLISHED')
            """,
            listing,
            unit,
            landlord,
        )
        await connection.execute(
            """
            INSERT INTO listing_versions (
                id, listing_id, version_number, moderation_status, public_address,
                private_address, district, rooms, description, rules
            )
            VALUES ($1, $2, 1, 'APPROVED', 'Demo', 'Demo 1', 'Demo', 1, 'Demo', '')
            """,
            version,
            listing,
        )
        await connection.executemany(
            """
            INSERT INTO rental_tariffs (id, listing_version_id, rental_type, rate, currency)
            VALUES ($1, $2, $3, $4, 'RUB')
            """,
            [(daily, version, "daily", RATE), (monthly, version, "monthly", RATE)],
        )
    return ListingSeed(unit, listing, version, landlord, tenant, daily)


@pytest_asyncio.fixture
async def connections(
    booking_database: str,
) -> AsyncIterator[tuple[asyncpg.Connection, asyncpg.Connection]]:
    writer = await asyncpg.connect(booking_database, timeout=5, command_timeout=8)
    try:
        reader = await asyncpg.connect(booking_database, timeout=5, command_timeout=8)
        try:
            yield writer, reader
        finally:
            await reader.close()
    finally:
        await writer.close()


def store_for(connection: asyncpg.Connection) -> BookingStore:
    return PostgresBookingStore(connection, loop=asyncio.get_running_loop())


async def reserve(connection: asyncpg.Connection, booking: Booking) -> Booking:
    return await asyncio.to_thread(store_for(connection).reserve, lambda: booking)


async def assert_saved_ids(
    connection: asyncpg.Connection, unit_id: UUID, expected: list[Booking]
) -> None:
    bookings = await connection.fetch(
        "SELECT id FROM bookings WHERE availability_unit_id = $1", unit_id
    )
    blocks = await connection.fetch(
        "SELECT id, booking_id FROM blocked_periods WHERE availability_unit_id = $1", unit_id
    )
    assert {row["id"] for row in bookings} == {booking.id for booking in expected}
    assert {(row["id"], row["booking_id"]) for row in blocks} == {
        (booking.blocked_period.id, booking.id) for booking in expected
    }


@pytest.mark.asyncio
async def test_reserve_persists_booking_snapshot_and_block(connections) -> None:
    writer, reader = connections
    listing = await insert_listing(writer)
    booking = listing.booking()
    calls = 0

    def build_booking() -> Booking:
        nonlocal calls
        calls += 1
        assert writer.is_in_transaction()
        return booking

    saved = await asyncio.to_thread(store_for(writer).reserve, build_booking)
    assert saved == booking
    assert calls == 1

    row = await reader.fetchrow(
        """
        SELECT id, listing_id, listing_version_id, availability_unit_id, tenant_id, landlord_id,
            start_date, end_date, status, total_price, currency, rental_terms, rental_tariff_id,
            deadline_at, checkin_at, checkout_at, created_at, confirmed_at, checked_in_at
        FROM bookings WHERE id = $1
        """,
        saved.id,
    )
    assert row is not None
    values = dict(row)
    assert json.loads(values.pop("rental_terms")) == {
        "rental_type": saved.rental_terms.rental_type,
        "rate": str(saved.rental_terms.rate.amount),
        "currency": saved.rental_terms.rate.currency,
        "terms": saved.rental_terms.terms,
    }
    assert isinstance(values["total_price"], Decimal)
    assert values == {
        "id": saved.id,
        "listing_id": saved.listing_id,
        "listing_version_id": saved.listing_version_id,
        "availability_unit_id": saved.availability_unit_id,
        "tenant_id": saved.tenant_id,
        "landlord_id": saved.landlord_id,
        "start_date": saved.period.start_date,
        "end_date": saved.period.end_date,
        "status": saved.status.value,
        "total_price": saved.total_price.amount,
        "currency": saved.total_price.currency,
        "rental_tariff_id": listing.daily_tariff_id,
        "deadline_at": saved.deadline_at,
        "checkin_at": saved.checkin_at,
        "checkout_at": saved.checkout_at,
        "created_at": saved.created_at,
        "confirmed_at": saved.confirmed_at,
        "checked_in_at": saved.checked_in_at,
    }
    block = await reader.fetchrow(
        """
        SELECT id, booking_id, availability_unit_id, period, active
        FROM blocked_periods WHERE booking_id = $1
        """,
        saved.id,
    )
    assert block is not None
    assert dict(block) == {
        "id": saved.blocked_period.id,
        "booking_id": saved.id,
        "availability_unit_id": saved.availability_unit_id,
        "period": asyncpg.Range(START, BOUNDARY, lower_inc=True, upper_inc=False),
        "active": True,
    }


@pytest.mark.asyncio
async def test_reserve_rolls_back_overlapping_booking_on_the_shared_calendar(connections) -> None:
    writer, reader = connections
    listing = await insert_listing(writer)
    first = await reserve(writer, listing.booking())
    with pytest.raises(DatesUnavailable):
        await reserve(writer, listing.booking(rental_type="monthly"))
    await assert_saved_ids(reader, listing.unit_id, [first])
    assert await reader.fetchval(
        "SELECT active FROM blocked_periods WHERE booking_id = $1", first.id
    )


@pytest.mark.asyncio
async def test_reserve_rolls_back_when_second_insert_violates_block_id(connections) -> None:
    writer, reader = connections
    listing = await insert_listing(writer)
    first = await reserve(writer, listing.booking())
    second = listing.booking(BOUNDARY, END, block_id=first.blocked_period.id)

    with pytest.raises(BookingStoreError, match="Unable to persist the booking") as error:
        await reserve(writer, second)
    assert error.value.__cause__ is None
    assert "blocked_periods_pkey" not in str(error.value)
    await assert_saved_ids(reader, listing.unit_id, [first])


@pytest.mark.asyncio
async def test_reserve_accepts_adjacent_periods_and_overlap_for_another_unit(connections) -> None:
    writer, reader = connections
    listing = await insert_listing(writer)
    other_listing = await insert_listing(writer)
    first = await reserve(writer, listing.booking())
    adjacent = await reserve(writer, listing.booking(BOUNDARY, END, "monthly"))
    unrelated = await reserve(writer, other_listing.booking())

    await assert_saved_ids(reader, listing.unit_id, [first, adjacent])
    await assert_saved_ids(reader, other_listing.unit_id, [unrelated])


@pytest.mark.asyncio
async def test_caller_can_rollback_a_successful_reserve(connections) -> None:
    writer, reader = connections
    listing = await insert_listing(writer)
    booking = listing.booking()
    transaction = writer.transaction()
    await transaction.start()
    try:
        assert await reserve(writer, booking) == booking
        await assert_saved_ids(writer, listing.unit_id, [booking])
        await assert_saved_ids(reader, listing.unit_id, [])
    finally:
        await transaction.rollback()
    await assert_saved_ids(reader, listing.unit_id, [])


@pytest.mark.asyncio
async def test_two_concurrent_reserves_leave_only_one_booking_and_block(connections) -> None:
    winner, challenger = connections
    listing = await insert_listing(winner)
    first = listing.booking()
    second = listing.booking(rental_type="monthly")

    async def reserve_challenger() -> None:
        async with challenger.transaction():
            with pytest.raises(DatesUnavailable):
                await reserve(challenger, second)
            # A failed savepoint leaves the caller's transaction usable.
            await assert_saved_ids(challenger, listing.unit_id, [first])

    async with (
        asyncio.timeout(12),
        asyncio.TaskGroup() as transactions,
        winner.transaction(),
    ):
        await reserve(winner, first)
        transactions.create_task(reserve_challenger())
        # Commit the first booking only after the other backend is blocked by it.
        while not await winner.fetchval(
            "SELECT pg_backend_pid() = ANY(pg_blocking_pids($1))", challenger.get_server_pid()
        ):
            await asyncio.sleep(0.01)

    await assert_saved_ids(challenger, listing.unit_id, [first])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("left", "right", "overlap"),
    [
        pytest.param(START, date(2030, 2, 2), False, id="touches-start"),
        pytest.param(BOUNDARY, END, False, id="touches-end"),
        pytest.param(START, date(2030, 2, 4), True, id="overlaps-start"),
        pytest.param(date(2030, 2, 20), END, True, id="overlaps-end"),
        pytest.param(date(2030, 2, 10), date(2030, 2, 20), True, id="inside"),
        pytest.param(START, END, True, id="contains"),
        pytest.param(date(2030, 2, 2), BOUNDARY, True, id="identical"),
    ],
)
async def test_reserve_period_relationships(connections, left, right, overlap) -> None:
    writer, reader = connections
    listing = await insert_listing(writer)
    async with writer.transaction():
        await reserve(writer, listing.booking(start=date(2030, 2, 2)))
        contender = listing.booking(left, right, "monthly")
        if overlap:
            with pytest.raises(DatesUnavailable):
                await reserve(writer, contender)
        else:
            assert await reserve(writer, contender) == contender
        # The second database connection cannot see the fixture transaction.
        await assert_saved_ids(reader, listing.unit_id, [])
