"""Integration with the actual PDF job and the PostgreSQL settlement ledger."""

import asyncio
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
from fastapi.testclient import TestClient
from test_v1_accounts import REGISTRATION, ROOT, accounts_client, verify_contract

from rental_app.contracts.pdf_jobs import process_one
from rental_app.contracts.pdf_render import resolve_font

__all__ = ["accounts_client"]


def test_virtual_payment_cancellation_and_deadlines(
    accounts_client: tuple[str, TestClient],
) -> None:
    dsn, client = accounts_client

    @asynccontextmanager
    async def connections() -> AsyncIterator[asyncpg.Connection]:
        connection = await asyncpg.connect(dsn)
        try:
            yield connection
        finally:
            await connection.close()

    async def execute(sql: str, *args: object) -> None:
        async with connections() as connection:
            await connection.execute(sql, *args)

    def register(email: str) -> None:
        assert client.post("/v1/accounts", json={**REGISTRATION, "email": email}).status_code == 201

    def authenticate(email: str) -> dict[str, str]:
        result = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert result.status_code == 200
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    asyncio.run(execute((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")))
    register("virtual-renter@example.net")
    register("virtual-stranger@example.net")
    asyncio.run(
        execute(
            """
            UPDATE accounts SET email = 'virtual-owner@example.net',
                password_hash = (SELECT password_hash FROM accounts
                                 WHERE email = 'virtual-renter@example.net')
            WHERE id = '00000000-0000-4000-8000-000000000002'
            """
        )
    )
    renter = authenticate("virtual-renter@example.net")
    owner = authenticate("virtual-owner@example.net")
    stranger = authenticate("virtual-stranger@example.net")

    def book(start: str, end: str) -> tuple[str, str]:
        response = client.post(
            "/v1/bookings",
            headers={**renter, "Idempotency-Key": str(uuid4())},
            json={
                "listing_id": "00000000-0000-4000-8000-000000000101",
                "rental_type": "daily",
                "start_date": start,
                "end_date": end,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()["id"], response.json()["total_price"]

    first, price = book("2032-01-10", "2032-01-11")
    root = f"/v1/bookings/{first}"
    assert client.post(f"{root}/confirmation", headers=owner).status_code == 201
    assert client.post(f"{root}/payment", headers=renter).status_code == 409
    assert client.post(f"{root}/payment", headers=owner).status_code == 403
    assert client.get(f"{root}/payment/operations", headers=stranger).status_code == 404
    assert asyncio.run(process_one(connections, resolve_font(None)))

    with ThreadPoolExecutor(max_workers=2) as executor:
        replies = list(
            executor.map(lambda unused: client.post(f"{root}/payment", headers=renter), range(2))
        )
    assert sorted(result.status_code for result in replies) == [200, 201]
    for reply in replies:
        verify_contract("/v1/bookings/{id}/payment", "POST", reply, identifier=first)
        assert reply.json() == replies[0].json()
        assert reply.json()["amount"] == price
    assert client.get(replies[0].headers["Location"], headers=owner).json()["status"] == "HELD"

    assert client.post(f"{root}/cancellation", headers=owner).status_code == 422
    cancelled = client.post(f"{root}/cancellation", headers=owner, json={"reason": "Переезд"})
    assert cancelled.status_code == 201, cancelled.text
    verify_contract("/v1/bookings/{id}/cancellation", "POST", cancelled, identifier=first)
    assert cancelled.json()["reason"] == "Переезд"
    assert client.get(cancelled.headers["Location"], headers=renter).json() == cancelled.json()
    ledger = client.get(f"{root}/payment/operations", headers=owner)
    verify_contract("/v1/bookings/{id}/payment/operations", "GET", ledger, identifier=first)
    assert [(row["operation"], row["amount"]) for row in ledger.json()["items"]] == [
        ("HOLD", price),
        ("REFUND", price),
    ]
    assert client.post(f"{root}/cancellation", headers=renter).status_code == 409
    assert client.post(f"{root}/payment", headers=renter).status_code == 409

    second, _ = book("2032-01-10", "2032-01-11")
    second_path = f"/v1/bookings/{second}"
    assert client.post(f"{second_path}/cancellation", headers=owner).status_code == 409
    withdrawn = client.post(f"{second_path}/cancellation", headers=renter)
    assert withdrawn.status_code == 201
    assert withdrawn.json()["old_status"] == "PENDING"

    third, _ = book("2032-01-10", "2032-01-11")
    third_path = f"/v1/bookings/{third}"
    assert client.post(f"{third_path}/confirmation", headers=owner).status_code == 201
    asyncio.run(execute("UPDATE bookings SET deadline_at = clock_timestamp() WHERE id = $1", third))
    assert client.post(f"{third_path}/payment", headers=renter).status_code == 409
    assert client.get(third_path, headers=renter).json()["status"] == "EXPIRED"
    assert client.get(f"{third_path}/payment", headers=renter).json()["status"] == "NOT_PAID"

    fourth, _ = book("2032-01-11", "2032-01-12")
    fourth_path = f"/v1/bookings/{fourth}"
    assert client.post(f"{fourth_path}/confirmation", headers=owner).status_code == 201
    # The previously expired confirmed deal still has its queued initial job.
    assert asyncio.run(process_one(connections, resolve_font(None)))
    assert asyncio.run(process_one(connections, resolve_font(None)))
    assert client.post(f"{fourth_path}/payment", headers=renter).status_code == 201
    asyncio.run(
        execute("UPDATE bookings SET deadline_at = clock_timestamp() WHERE id = $1", fourth)
    )
    assert client.post(f"{fourth_path}/payment", headers=renter).status_code == 409
    assert client.get(fourth_path, headers=renter).json()["status"] == "CANCELLED"
    assert client.get(f"{fourth_path}/payment", headers=renter).json()["status"] == "REFUNDED"
