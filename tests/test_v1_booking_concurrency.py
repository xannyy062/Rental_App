"""Race checks against the new authenticated REST and the real PostgreSQL store."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import asyncpg
from fastapi.testclient import TestClient
from test_v1_accounts import REGISTRATION, ROOT, accounts_client

__all__ = ["accounts_client"]


def test_twenty_overlapping_v1_bookings_only_one_wins(
    accounts_client: tuple[str, TestClient],
) -> None:
    dsn, client = accounts_client
    listing = "00000000-0000-4000-8000-000000000101"

    async def seed_and_count(seed: bool) -> tuple[int, int]:
        connection = await asyncpg.connect(dsn)
        try:
            if seed:
                await connection.execute(
                    (ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")
                )
            bookings = await connection.fetchval("SELECT count(*) FROM bookings")
            periods = await connection.fetchval("SELECT count(*) FROM blocked_periods WHERE active")
            return bookings, periods
        finally:
            await connection.close()

    assert asyncio.run(seed_and_count(True)) == (0, 0)
    assert client.post("/v1/accounts", json=REGISTRATION).status_code == 201
    token_reply = client.post(
        "/v1/auth/token",
        json={"email": REGISTRATION["email"], "password": REGISTRATION["password"]},
    )
    assert token_reply.status_code == 200
    auth_header = f"Bearer {token_reply.json()['access_token']}"
    payload = {
        "listing_id": listing,
        "rental_type": "daily",
        "start_date": "2032-01-18",
        "end_date": "2032-01-21",
    }

    def book(_: int) -> int:
        reply = client.post(
            "/v1/bookings",
            headers={"Authorization": auth_header, "Idempotency-Key": str(uuid4())},
            json=payload,
        )
        if reply.status_code == 409:
            assert reply.json()["type"] == "/problems/dates-unavailable"
        return reply.status_code

    with ThreadPoolExecutor(max_workers=20) as workers:
        statuses = sorted(workers.map(book, range(20)))
    assert statuses == [201, *([409] * 19)]
    assert asyncio.run(seed_and_count(False)) == (1, 1)
