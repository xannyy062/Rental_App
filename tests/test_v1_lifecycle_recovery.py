"""NFR-06 recovery from persisted tasks after a real scheduler outage."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from time import monotonic

import asyncpg
from fastapi.testclient import TestClient
from test_v1_accounts import ROOT, accounts_client

from rental_app.bookings.lifecycle import advance_one, run_lifecycle

__all__ = ["accounts_client"]

# Synthetic history only. No clock changes or test hooks in the deployed service.
SEED = """
    INSERT INTO bookings (
        id, listing_id, listing_version_id, availability_unit_id, tenant_id, landlord_id,
        start_date, end_date, status, total_price, currency, rental_terms, rental_tariff_id,
        deadline_at, checkin_at, checkout_at, created_at, confirmed_at
    )
    SELECT gen_random_uuid(), l.id, v.id, l.availability_unit_id, a.id, l.landlord_id,
           current_date - n, current_date - n + 1, 'SIGNED', t.rate, 'RUB', '{}', t.id,
           now() - (n+1)*interval '1 day', now() - n*interval '1 day',
           now() - (n-1)*interval '1 day', now() - (n+3)*interval '1 day',
           now() - (n+2)*interval '1 day'
    FROM listings l JOIN listing_versions v ON v.listing_id=l.id
    JOIN rental_tariffs t ON t.listing_version_id=v.id AND t.rental_type='daily'
    CROSS JOIN accounts a CROSS JOIN generate_series(2, 21) n
    WHERE a.email='tenant@example.test';
    INSERT INTO payment_operations(id,booking_id,operation,amount,created_at)
    SELECT gen_random_uuid(), id, 'HOLD', total_price, confirmed_at FROM bookings;
"""


def test_recover_twenty_due_deals_after_two_minutes(
    accounts_client: tuple[str, TestClient],
) -> None:
    dsn, _ = accounts_client

    @asynccontextmanager
    async def connections() -> AsyncIterator[asyncpg.Connection]:
        connection = await asyncpg.connect(dsn)
        try:
            yield connection
        finally:
            await connection.close()

    async def stop(task: asyncio.Task[None]) -> None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    async def recover() -> None:
        async with connections() as db:
            await db.execute((ROOT / "scripts/seed-lr04-demo.sql").read_text(encoding="utf-8"))
            scheduler = asyncio.create_task(run_lifecycle(connections))
            await asyncio.sleep(1)
            await stop(scheduler)
            await db.execute(SEED)
            await asyncio.sleep(120)
            assert await db.fetchval("SELECT count(*) FROM bookings WHERE status='SIGNED'") == 20
            start = monotonic()
            scheduler = asyncio.create_task(run_lifecycle(connections))
            try:
                async with asyncio.timeout(60):
                    while await db.fetchval("SELECT count(*) FROM bookings WHERE status='SIGNED'"):
                        await asyncio.sleep(0.1)
                print(f"NFR-06: completed 20 deals in {monotonic() - start:.2f} seconds")
            finally:
                await stop(scheduler)
            assert not await advance_one(connections)
            assert (
                await db.fetchval(
                    """
                SELECT count(*) FROM bookings b
                WHERE status='COMPLETED' AND checked_in_at=checkin_at
                AND (SELECT count(*) FROM booking_status_changes c
                     WHERE c.booking_id=b.id AND c.new_status='COMPLETED')=1
                AND (SELECT count(*) FROM payment_operations p WHERE p.booking_id=b.id)=3
                AND EXISTS (SELECT FROM payment_operations p WHERE p.booking_id=b.id
                            AND operation='COMMISSION' AND amount=250.05)
                AND EXISTS (SELECT FROM payment_operations p WHERE p.booking_id=b.id
                            AND operation='PAYOUT' AND amount=2250.45)
                """
                )
                == 20
            )

    asyncio.run(recover())
