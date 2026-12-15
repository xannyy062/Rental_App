import asyncio
import os
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

ROOT = Path(__file__).resolve().parents[1]
DISABLED_HASH = "$argon2id$v=19$m=32768,t=3,p=2$AAAAAAAAAAAAAAAAAAAAAA$" + "A" * 43
TABLES = {
    "accounts",
    "rental_units",
    "listings",
    "listing_versions",
    "rental_tariffs",
    "available_periods",
    "bookings",
    "blocked_periods",
    "refresh_sessions",
    "idempotency_keys",
    "moderation_decisions",
    "booking_status_changes",
    "rental_agreements",
    "contract_versions",
    "pdf_generations",
    "amenities",
    "listing_visibility_decisions",
    "photo_uploads",
    "listing_photos",
    "listing_amenities",
    "payment_operations",
    "signature_codes",
    "contract_signatures",
    "complaints",
    "moderation_case_decisions",
    "account_status_decisions",
    "reviews",
    "conversations",
    "conversation_messages",
    "in_app_notifications",
    "outbox_events",
    "booking_mail_deliveries",
    "catalog_cache_outbox",
}


async def schema_state(dsn: str) -> tuple[set[str], bool]:
    connection = await asyncpg.connect(dsn)
    try:
        tables = await connection.fetch(
            """
            SELECT relname FROM pg_class
            WHERE relnamespace = 'public'::regnamespace
                AND relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
            """
        )
        constraint = await connection.fetchval(
            """
            SELECT EXISTS (
                SELECT FROM pg_constraint
                WHERE conname = 'blocked_periods_no_overlap'
                    AND contype = 'x'
                    AND conrelid = to_regclass('public.blocked_periods')
            )
            """
        )
        return {row["relname"] for row in tables}, bool(constraint)
    finally:
        await connection.close()


@pytest.fixture
def migration_database(monkeypatch: pytest.MonkeyPatch) -> tuple[str, Config]:
    dsn = os.getenv("MIGRATIONS_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set MIGRATIONS_TEST_DATABASE_URL to use a disposable PostgreSQL database")

    target = make_url(dsn)
    if target.drivername != "postgresql" or target.database != "rental_migrations_test":
        pytest.fail(
            "The migration test requires a disposable database named rental_migrations_test"
        )

    monkeypatch.setenv("DATABASE_URL", dsn)
    config = Config(str(ROOT / "alembic.ini"))
    asyncio.run(check_test_database(dsn))
    return dsn, config


async def check_test_database(dsn: str) -> None:
    connection = await asyncpg.connect(dsn)
    try:
        version = int(await connection.fetchval("SHOW server_version_num"))
        assert version // 10000 == 17, "The migration test requires PostgreSQL 17"
        assert await connection.fetchval("SELECT current_schema()") == "public"
    finally:
        await connection.close()

    tables, has_constraint = await schema_state(dsn)
    assert tables <= {"alembic_version"} and not has_constraint, "Test database must start empty"


def test_initial_schema_is_reversible(migration_database: tuple[str, Config]) -> None:
    dsn, config = migration_database
    empty_tables = {"alembic_version"}

    for _ in range(3):
        command.upgrade(config, "head")
        assert asyncio.run(schema_state(dsn)) == (TABLES | empty_tables, True)
        command.downgrade(config, "base")
        assert asyncio.run(schema_state(dsn)) == (empty_tables, False)
        command.upgrade(config, "head")
        assert asyncio.run(schema_state(dsn)) == (TABLES | empty_tables, True)
        command.downgrade(config, "base")
        assert asyncio.run(schema_state(dsn)) == (empty_tables, False)


async def insert_account(connection: asyncpg.Connection) -> UUID:
    account_id = uuid4()
    await connection.execute(
        """
        INSERT INTO accounts (id, email, phone, display_name, password_hash, status)
        VALUES ($1, $2, 'demo', 'Demo account', $3, 'ACTIVE')
        """,
        account_id,
        f"{account_id}@example.test",
        DISABLED_HASH,
    )
    return account_id


async def insert_listing(
    connection: asyncpg.Connection, landlord_id: UUID, apartment: str, *, canonical: bool = False
) -> UUID:
    address_column = "canonical_address" if canonical else "normalized_address"
    unit_id, listing_id = uuid4(), uuid4()
    await connection.execute(
        f"""
        INSERT INTO rental_units
            (id, landlord_id, city, street, building, apartment, {address_column})
        VALUES ($1, $2, 'Omsk', 'Demo', '1', $3, $4)
        """,
        unit_id,
        landlord_id,
        apartment,
        f"omsk|demo|1|{apartment}",
    )
    await connection.execute(
        """
        INSERT INTO listings (id, availability_unit_id, landlord_id, visibility)
        VALUES ($1, $2, $3, 'PUBLISHED')
        """,
        listing_id,
        unit_id,
        landlord_id,
    )
    return listing_id


async def insert_tariff(
    connection: asyncpg.Connection, listing_id: UUID, version_number: int, rental_type: str
) -> UUID:
    version_id, tariff_id = uuid4(), uuid4()
    await connection.execute(
        """
        INSERT INTO listing_versions (
            id, listing_id, version_number, moderation_status, public_address,
            private_address, district, rooms, description, rules
        )
        VALUES ($1, $2, $3, 'APPROVED', 'Demo', 'Demo 1', 'Demo', 1, 'Demo', '')
        """,
        version_id,
        listing_id,
        version_number,
    )
    created_at = await connection.fetchval(
        """
        INSERT INTO rental_tariffs (id, listing_version_id, rental_type, rate, currency)
        VALUES ($1, $2, $3, 1000.00, 'RUB')
        RETURNING created_at
        """,
        tariff_id,
        version_id,
        rental_type,
    )
    assert created_at is not None
    return tariff_id


async def insert_booking(
    connection: asyncpg.Connection, tariff_id: UUID, tenant_id: UUID, start: date, end: date
) -> UUID:
    booking_id = uuid4()
    await connection.execute(
        """
        INSERT INTO bookings (
            id, listing_id, listing_version_id, availability_unit_id, tenant_id,
            landlord_id, start_date, end_date, status, total_price, currency, rental_terms,
            rental_tariff_id, deadline_at, checkin_at, checkout_at, created_at
        )
        SELECT $1, l.id, v.id, l.availability_unit_id, $2, l.landlord_id, $3, $4,
            'PENDING', t.rate, t.currency, '{}'::jsonb, t.id, now(), now(), now(), now()
        FROM rental_tariffs t
        JOIN listing_versions v ON v.id = t.listing_version_id
        JOIN listings l ON l.id = v.listing_id
        WHERE t.id = $5
        """,
        booking_id,
        tenant_id,
        start,
        end,
        tariff_id,
    )
    return booking_id


async def insert_block(
    connection: asyncpg.Connection, booking_id: UUID, *, active: bool = True
) -> None:
    result = await connection.execute(
        """
        INSERT INTO blocked_periods (id, booking_id, availability_unit_id, period, active)
        SELECT $1, id, availability_unit_id, daterange(start_date, end_date, '[)'), $3
        FROM bookings WHERE id = $2
        """,
        uuid4(),
        booking_id,
        active,
    )
    assert result == "INSERT 0 1"


async def check_blocked_periods(dsn: str) -> None:
    start, boundary, end = date(2030, 1, 10), date(2030, 2, 12), date(2030, 3, 14)
    async with asyncpg.create_pool(dsn, min_size=2, max_size=2, command_timeout=10) as pool:
        async with pool.acquire() as connection:
            landlord_id = await insert_account(connection)
            tenant_id = await insert_account(connection)
            first_listing = await insert_listing(connection, landlord_id, "1", canonical=True)
            second_listing = await insert_listing(connection, landlord_id, "2", canonical=True)
            daily = await insert_tariff(connection, first_listing, 1, "daily")
            monthly = await insert_tariff(connection, first_listing, 2, "monthly")
            other_unit = await insert_tariff(connection, second_listing, 1, "daily")

        async def reserve_conflicting_period(backend_pid: asyncio.Future[int]) -> None:
            with pytest.raises(asyncpg.ExclusionViolationError) as conflict:
                async with pool.acquire() as connection, connection.transaction():
                    booking_id = await insert_booking(
                        connection, monthly, tenant_id, start, boundary
                    )
                    backend_pid.set_result(connection.get_server_pid())
                    await insert_block(connection, booking_id)
            assert conflict.value.constraint_name == "blocked_periods_no_overlap"

        async with (
            asyncio.timeout(15),
            asyncio.TaskGroup() as transactions,
            pool.acquire() as connection,
            connection.transaction(),
        ):
            winner = await insert_booking(connection, daily, tenant_id, start, boundary)
            await insert_block(connection, winner)
            backend_pid = asyncio.get_running_loop().create_future()
            transactions.create_task(reserve_conflicting_period(backend_pid))
            pid = await backend_pid
            # Commit only after PostgreSQL reports that the second insert is waiting.
            while not await connection.fetchval(
                "SELECT pg_backend_pid() = ANY(pg_blocking_pids($1))", pid
            ):
                await asyncio.sleep(0.01)

        async with pool.acquire() as connection:
            assert await connection.fetchval("SELECT count(*) FROM bookings") == 1
            assert await connection.fetchval("SELECT count(*) FROM blocked_periods") == 1
            period = await connection.fetchval(
                "SELECT period FROM blocked_periods WHERE booking_id = $1", winner
            )
            assert period == asyncpg.Range(start, boundary, lower_inc=True, upper_inc=False)

            adjacent = await insert_booking(connection, monthly, tenant_id, boundary, end)
            await insert_block(connection, adjacent)
            unrelated = await insert_booking(connection, other_unit, tenant_id, start, boundary)
            await insert_block(connection, unrelated)
            history = await insert_booking(connection, daily, tenant_id, start, boundary)
            await insert_block(connection, history, active=False)

            with pytest.raises(asyncpg.ExclusionViolationError) as conflict:
                await connection.execute(
                    "UPDATE blocked_periods SET active = true WHERE booking_id = $1", history
                )
            assert conflict.value.constraint_name == "blocked_periods_no_overlap"

            for invalid_period in (
                asyncpg.Range(empty=True),
                asyncpg.Range(None, boundary),
                asyncpg.Range(start, None),
            ):
                with pytest.raises(asyncpg.CheckViolationError) as invalid:
                    await connection.execute(
                        "UPDATE blocked_periods SET period = $1 WHERE booking_id = $2",
                        invalid_period,
                        adjacent,
                    )
                assert invalid.value.constraint_name == "blocked_periods_half_open"

            with pytest.raises(asyncpg.CheckViolationError) as reversed_dates:
                await insert_booking(connection, daily, tenant_id, end, boundary)
            assert reversed_dates.value.constraint_name == "bookings_dates_ordered"

            await connection.execute(
                "UPDATE blocked_periods SET active = false WHERE booking_id = $1", winner
            )
            updated = await connection.execute(
                "UPDATE blocked_periods SET active = true WHERE booking_id = $1", history
            )
            assert updated == "UPDATE 1"


def test_initial_schema_enforces_blocked_periods(migration_database: tuple[str, Config]) -> None:
    dsn, config = migration_database
    command.upgrade(config, "head")
    try:
        asyncio.run(check_blocked_periods(dsn))
    finally:
        command.downgrade(config, "base")


def test_tenant_booking_index_applies_and_rolls_back(
    migration_database: tuple[str, Config],
) -> None:
    dsn, config = migration_database

    async def has_index() -> bool:
        connection = await asyncpg.connect(dsn)
        try:
            return bool(
                await connection.fetchval(
                    "SELECT to_regclass('public.bookings_tenant_created_id_idx') IS NOT NULL"
                )
            )
        finally:
            await connection.close()

    command.upgrade(config, "0001")
    try:
        assert not asyncio.run(has_index())
        command.upgrade(config, "0002")
        assert asyncio.run(has_index())
        command.downgrade(config, "0001")
        assert not asyncio.run(has_index())
        command.upgrade(config, "0002")
        assert asyncio.run(has_index())
    finally:
        command.downgrade(config, "base")


def test_status_history_expansion_backfills_only_verified_pending_facts(
    migration_database: tuple[str, Config],
) -> None:
    dsn, config = migration_database

    async def seed_older_records() -> tuple[UUID, UUID]:
        connection = await asyncpg.connect(dsn)
        try:
            landlord = await insert_account(connection)
            tenant = await insert_account(connection)
            listing = await insert_listing(connection, landlord, "1")
            tariff = await insert_tariff(connection, listing, 1, "daily")
            start, end = date(2030, 3, 10), date(2030, 3, 13)
            pending = await insert_booking(connection, tariff, tenant, start, end)
            confirmed = await insert_booking(connection, tariff, tenant, start, end)
            await connection.execute(
                "UPDATE bookings SET status = 'CONFIRMED', confirmed_at = now() WHERE id = $1",
                confirmed,
            )
            return pending, confirmed
        finally:
            await connection.close()

    async def verify(pending: UUID, confirmed: UUID, *, expanded: bool) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            assert await connection.fetchval(
                "SELECT confirmed_at FROM bookings WHERE id = $1", confirmed
            )
            if expanded:
                rows = await connection.fetch(
                    "SELECT booking_id, old_status, new_status FROM booking_status_changes"
                )
                assert [tuple(row) for row in rows] == [(pending, None, "PENDING")]
            else:
                assert await connection.fetchval(
                    "SELECT to_regclass('public.booking_status_changes') IS NULL"
                )
        finally:
            await connection.close()

    command.upgrade(config, "0005")
    try:
        pending, confirmed = asyncio.run(seed_older_records())
        command.upgrade(config, "0006")
        asyncio.run(verify(pending, confirmed, expanded=True))
        command.downgrade(config, "0005")
        asyncio.run(verify(pending, confirmed, expanded=False))
        command.upgrade(config, "0006")
        asyncio.run(verify(pending, confirmed, expanded=True))
    finally:
        command.downgrade(config, "base")


def test_canonical_address_expand_and_backfill(migration_database: tuple[str, Config]) -> None:
    dsn, config = migration_database

    async def seed_before_expand() -> UUID:
        conn = await asyncpg.connect(dsn)
        try:
            landlord = await insert_account(conn)
            await conn.execute(
                """
                INSERT INTO rental_units
                    (id,landlord_id,city,street,building,apartment,normalized_address)
                SELECT gen_random_uuid(),$1,'Омск','Учебная','17',n::text,
                    'omsk|учебная|17|' || n::text
                FROM generate_series(1, 12000) n
                """,
                landlord,
            )
            return landlord
        finally:
            await conn.close()

    async def verify_after_expand(landlord: UUID) -> UUID:
        conn = await asyncpg.connect(dsn)
        try:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rental_units WHERE canonical_address IS NULL"
                )
                == 12000
            )
            old_id = uuid4()
            await conn.execute(
                """
                INSERT INTO rental_units
                    (id,landlord_id,city,street,building,apartment,normalized_address)
                VALUES ($1,$2,'Омск','Учебная','17','12001','omsk|учебная|17|12001')
                """,
                old_id,
                landlord,
            )
            assert (
                await conn.fetchval(
                    "SELECT canonical_address FROM rental_units WHERE id=$1", old_id
                )
                == "omsk|учебная|17|12001"
            )
            await conn.execute(
                "UPDATE rental_units SET normalized_address='omsk|учебная|17|12002' WHERE id=$1",
                old_id,
            )
            assert (
                await conn.fetchval(
                    "SELECT canonical_address FROM rental_units WHERE id=$1", old_id
                )
                == "omsk|учебная|17|12002"
            )
            return old_id
        finally:
            await conn.close()

    async def verify_after_backfill(landlord: UUID, old_id: UUID) -> None:
        conn = await asyncpg.connect(dsn)
        try:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rental_units WHERE canonical_address = normalized_address"
                )
                == 12001
            )
            assert await conn.fetchval(
                "SELECT to_regclass('public.rental_units_canonical_address_unique') IS NOT NULL"
            )
            # A still-deployed old writer works after validation, when it omits the v2 key.
            now_id = uuid4()
            await conn.execute(
                """
                INSERT INTO rental_units
                    (id,landlord_id,city,street,building,apartment,normalized_address)
                VALUES ($1,$2,'Омск','Учебная','17','12003','omsk|учебная|17|12003')
                """,
                now_id,
                landlord,
            )
            assert (
                await conn.fetchval(
                    "SELECT canonical_address FROM rental_units WHERE id=$1", now_id
                )
                == "omsk|учебная|17|12003"
            )
            assert (
                await conn.fetchval(
                    "SELECT normalized_address FROM rental_units WHERE id=$1", old_id
                )
                == "omsk|учебная|17|12002"
            )
            await conn.execute("DELETE FROM rental_units WHERE id=$1", now_id)
        finally:
            await conn.close()

    async def verify_restored_legacy(landlord: UUID) -> None:
        conn = await asyncpg.connect(dsn)
        try:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rental_units WHERE landlord_id=$1", landlord
                )
                == 12001
            )
            assert (
                await conn.fetchval(
                    """
                SELECT count(*) FROM information_schema.columns
                WHERE table_name='rental_units' AND column_name='canonical_address'
                """
                )
                == 0
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rental_units "
                    "WHERE normalized_address='omsk|учебная|17|12002'"
                )
                == 1
            )
        finally:
            await conn.close()

    command.upgrade(config, "0016")
    try:
        landlord = asyncio.run(seed_before_expand())
        command.upgrade(config, "0017")
        old_id = asyncio.run(verify_after_expand(landlord))
        command.upgrade(config, "0018")
        asyncio.run(verify_after_backfill(landlord, old_id))
        command.downgrade(config, "0017")
        command.upgrade(config, "0018")
        asyncio.run(verify_after_backfill(landlord, old_id))
        command.downgrade(config, "0016")
        asyncio.run(verify_restored_legacy(landlord))
    finally:
        command.downgrade(config, "base")


def test_canonical_address_cutover_contract_and_rollback(
    migration_database: tuple[str, Config],
) -> None:
    dsn, config = migration_database
    start, end = date(2030, 1, 10), date(2030, 1, 12)

    async def cutover() -> tuple[UUID, UUID, UUID]:
        conn = await asyncpg.connect(dsn)
        try:
            landlord, tenant = await insert_account(conn), await insert_account(conn)
            legacy = await insert_listing(conn, landlord, "1")
            listing = await insert_listing(conn, landlord, "2", canonical=True)
            tariff = await insert_tariff(conn, listing, 1, "daily")
            booking = await insert_booking(conn, tariff, tenant, start, end)
            await insert_block(conn, booking)
            unit = await conn.fetchval(
                "SELECT availability_unit_id FROM listings WHERE id = $1", listing
            )
            assert unit is not None
            assert await conn.fetchval(
                "SELECT bool_and(normalized_address = canonical_address) FROM rental_units"
            )
            await conn.execute(
                "UPDATE rental_units SET canonical_address = 'omsk|demo|1|02' WHERE id = $1", unit
            )
            assert (
                await conn.fetchval(
                    "SELECT normalized_address FROM rental_units WHERE id = $1", unit
                )
                == "omsk|demo|1|02"
            )
            with pytest.raises(asyncpg.CheckViolationError, match="Conflicting"):
                await conn.execute(
                    "UPDATE rental_units SET normalized_address = 'old', canonical_address = 'new' "
                    "WHERE id = $1",
                    unit,
                )
            with pytest.raises(asyncpg.UniqueViolationError):
                await insert_listing(conn, landlord, "1", canonical=True)

            # Simulate an interrupted/manual cutover, never on a shared DB.
            await conn.execute(
                "ALTER TABLE rental_units DISABLE TRIGGER rental_unit_address_bridge"
            )
            await conn.execute(
                "UPDATE rental_units SET canonical_address = 'mismatched' "
                "WHERE id = (SELECT availability_unit_id FROM listings WHERE id = $1)",
                legacy,
            )
            await conn.execute("ALTER TABLE rental_units ENABLE TRIGGER rental_unit_address_bridge")
            return landlord, unit, booking
        finally:
            await conn.close()

    async def repair_after_rejected_contract() -> None:
        conn = await asyncpg.connect(dsn)
        try:
            assert await conn.fetchval("SELECT version_num FROM alembic_version") == "0018"
            assert (
                await conn.execute(
                    "UPDATE rental_units SET canonical_address = normalized_address "
                    "WHERE canonical_address = 'mismatched'"
                )
                == "UPDATE 1"
            )
        finally:
            await conn.close()

    async def verify_contract(
        landlord: UUID, unit: UUID, booking: UUID, *, create_new: bool
    ) -> UUID | None:
        conn = await asyncpg.connect(dsn)
        try:
            assert (
                await conn.fetchval(
                    """
                SELECT b.availability_unit_id
                FROM bookings b JOIN blocked_periods p ON p.booking_id = b.id
                JOIN rental_units u ON u.id = b.availability_unit_id
                WHERE b.id = $1 AND p.availability_unit_id = u.id AND p.active
                  AND u.canonical_address = 'omsk|demo|1|02' AND u.building_part IS NULL
                """,
                    booking,
                )
                == unit
            )
            assert not await conn.fetchval("SELECT to_regprocedure('mirror_rental_unit_address()')")
            with pytest.raises(asyncpg.UndefinedColumnError):
                await conn.execute("SELECT normalized_address FROM rental_units")
            with pytest.raises(asyncpg.UniqueViolationError) as duplicate:
                await insert_listing(conn, landlord, "02", canonical=True)
            assert duplicate.value.constraint_name == "rental_units_canonical_address_unique"
            if create_new:
                new_listing = await insert_listing(conn, landlord, "3", canonical=True)
                return await conn.fetchval(
                    "SELECT availability_unit_id FROM listings WHERE id = $1", new_listing
                )
            return None
        finally:
            await conn.close()

    async def verify_rollback(landlord: UUID, new_unit: UUID) -> None:
        conn = await asyncpg.connect(dsn)
        try:
            assert await conn.fetchval(
                """
                SELECT normalized_address = canonical_address
                    AND canonical_address = 'omsk|demo|1|3'
                FROM rental_units WHERE id = $1
                """,
                new_unit,
            )
            await insert_listing(conn, landlord, "4")
            assert (
                await conn.fetchval(
                    "SELECT canonical_address FROM rental_units "
                    "WHERE normalized_address = 'omsk|demo|1|4'"
                )
                == "omsk|demo|1|4"
            )
        finally:
            await conn.close()

    command.upgrade(config, "0018")
    try:
        landlord, unit, booking = asyncio.run(cutover())
        with pytest.raises(DBAPIError, match="not ready for contract"):
            command.upgrade(config, "0019")
        asyncio.run(repair_after_rejected_contract())
        command.upgrade(config, "0019")
        new_unit = asyncio.run(verify_contract(landlord, unit, booking, create_new=True))
        assert new_unit is not None
        command.downgrade(config, "0018")
        asyncio.run(verify_rollback(landlord, new_unit))
        command.upgrade(config, "0019")
        asyncio.run(verify_contract(landlord, unit, booking, create_new=False))
    finally:
        command.downgrade(config, "base")


def test_address_expand_preserves_legacy_writes(migration_database: tuple[str, Config]) -> None:
    dsn, config = migration_database

    async def write(*, expanded: bool) -> None:
        conn = await asyncpg.connect(dsn)
        try:
            if expanded:
                assert (
                    await conn.fetchval(
                        "SELECT count(*) FROM rental_units WHERE canonical_address IS NULL"
                    )
                    == 1
                )
            owner = await insert_account(conn)
            await insert_listing(conn, owner, "1")
            if expanded:
                await conn.execute(
                    "UPDATE rental_units SET normalized_address = 'omsk|demo|1|01' "
                    "WHERE landlord_id = $1",
                    owner,
                )
                assert (
                    await conn.fetchval(
                        "SELECT canonical_address FROM rental_units WHERE landlord_id = $1", owner
                    )
                    == "omsk|demo|1|01"
                )
            else:
                assert not await conn.fetchval(
                    """
                    SELECT EXISTS (
                        SELECT FROM information_schema.columns WHERE table_name = 'rental_units'
                            AND column_name = 'canonical_address'
                    )
                    """
                )
        finally:
            await conn.close()

    command.upgrade(config, "0016")
    try:
        asyncio.run(write(expanded=False))
        command.upgrade(config, "0017")
        asyncio.run(write(expanded=True))
        command.downgrade(config, "0016")
        asyncio.run(write(expanded=False))
    finally:
        command.downgrade(config, "base")


def test_catalog_outbox_is_transactional(migration_database: tuple[str, Config]) -> None:
    dsn, config = migration_database
    command.upgrade(config, "head")
    try:
        asyncio.run(check_catalog_outbox(dsn))
    finally:
        command.downgrade(config, "base")


async def check_catalog_outbox(dsn: str) -> None:
    async with (
        asyncpg.create_pool(dsn, min_size=2, max_size=2) as pool,
        pool.acquire() as writer,
        pool.acquire() as reader,
    ):
        owner = await insert_account(writer)
        listing = await insert_listing(writer, owner, "99", canonical=True)
        initial, revised = uuid4(), uuid4()
        insert = """
            INSERT INTO listing_versions (
                id, listing_id, version_number, moderation_status, public_address,
                private_address, district, rooms, description, rules
            ) VALUES ($1, $2, $3, $4, 'Demo', 'Demo 1', 'Demo', 1, 'Demo', '')
        """
        query = """
            SELECT event_type, affected_version_ids FROM catalog_cache_outbox
            WHERE listing_id=$1
        """
        await writer.execute(insert, initial, listing, 1, "APPROVED")
        assert not await reader.fetch(query, listing)
        transaction = writer.transaction()
        await transaction.start()
        await writer.execute(insert, revised, listing, 2, "PENDING_REVIEW")
        assert len(await writer.fetch(query, listing)) == 1
        assert not await reader.fetch(query, listing)
        await transaction.rollback()
        assert not await reader.fetch(query, listing)
        async with writer.transaction():
            await writer.execute(insert, revised, listing, 2, "PENDING_REVIEW")
            assert not await reader.fetch(query, listing)
        assert len(await reader.fetch(query, listing)) == 1
        await writer.execute(
            "UPDATE listing_versions SET moderation_status='APPROVED' WHERE id=$1", revised
        )
        visibility = """
            INSERT INTO listing_visibility_decisions (id, listing_id, actor_id, outcome, reason)
            VALUES (gen_random_uuid(), $1, $2, $3, 'Catalog test')
        """
        for outcome in ("HIDE", "ALLOW_RESTORE", "RESTORE"):
            await writer.execute(visibility, listing, owner, outcome)
        await writer.execute(
            "UPDATE listings SET account_hidden=true, visibility='HIDDEN' WHERE id=$1",
            listing,
        )
        rows = [
            (row["event_type"], row["affected_version_ids"])
            for row in await reader.fetch(query, listing)
        ]
        assert sorted(rows) == sorted(
            [
                ("ListingRevised", [initial, revised]),
                ("ListingApproved", [initial, revised]),
                ("ListingHidden", [revised]),
                ("ListingRestored", [revised]),
                ("ListingHidden", [revised]),
            ]
        )
