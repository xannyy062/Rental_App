"""Complaint target authorization and real, independently audited effects."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
from fastapi.testclient import TestClient
from test_v1_accounts import REGISTRATION, ROOT, accounts_client, verify_contract

from rental_app.bookings.lifecycle import advance_one
from rental_app.contracts.pdf_jobs import process_one
from rental_app.contracts.pdf_render import resolve_font

__all__ = ["accounts_client"]


def test_moderation_measures_are_scoped_and_transactional(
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

    async def sql(query: str, *args: object) -> None:
        async with connections() as connection:
            await connection.execute(query, *args)

    def login(email: str) -> dict[str, str]:
        result = client.post(
            "/v1/auth/token",
            json={
                "email": email,
                "password": REGISTRATION["password"],
            },
        )
        assert result.status_code == 200, result.text
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    owner_email = "example-landlord@example.net"
    tenant_email = "example-tenant@example.net"
    moderator_email = "example-moderator@example.net"
    others = ("example-stranger@example.net", tenant_email, moderator_email)
    for email in others:
        assert client.post("/v1/accounts", json={**REGISTRATION, "email": email}).status_code == 201
    asyncio.run(sql((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")))
    asyncio.run(
        sql(
            """
        UPDATE accounts SET email=$1,
            password_hash=(SELECT password_hash FROM accounts WHERE email=$2)
        WHERE id='00000000-0000-4000-8000-000000000002'
        """,
            owner_email,
            tenant_email,
        )
    )
    asyncio.run(sql("UPDATE accounts SET is_moderator=true WHERE email=$1", moderator_email))
    owner, tenant, moderator, stranger = (
        login(owner_email),
        login(tenant_email),
        login(moderator_email),
        login(others[0]),
    )
    owner_id = client.get("/v1/accounts/me", headers=owner).json()["id"]
    listing_id = "00000000-0000-4000-8000-000000000101"
    listing = f"/v1/listings/{listing_id}"
    booking = client.post(
        "/v1/bookings",
        headers={**tenant, "Idempotency-Key": str(uuid4())},
        json={
            "listing_id": listing_id,
            "rental_type": "daily",
            "start_date": "2032-01-12",
            "end_date": "2032-01-14",
        },
    )
    assert booking.status_code == 201, booking.text
    booking_id = booking.json()["id"]
    path = f"/v1/bookings/{booking_id}"
    assert client.post(f"{path}/confirmation", headers=owner).status_code == 201
    assert asyncio.run(process_one(connections, resolve_font(None)))
    assert client.post(f"{path}/payment", headers=tenant).status_code == 201

    def reason_for(kind: str, ident: str) -> dict[str, str]:
        return {"target_type": kind, "target_id": ident, "reason": "Учебная проверка"}

    report = reason_for("booking", booking_id)
    assert client.post("/v1/complaints", headers=stranger, json=report).status_code == 404
    assert client.get("/v1/moderation/complaints", headers=stranger).status_code == 403
    assert client.get(f"{path}/contract/pdf?kind=INITIAL", headers=moderator).status_code == 404
    complaint = client.post("/v1/complaints", headers=tenant, json=report)
    assert complaint.status_code == 201, complaint.text
    verify_contract("/v1/complaints", "POST", complaint)
    ident = complaint.json()["id"]
    case = complaint.headers["Location"]
    assert client.get(case, headers=tenant).json()["status"] == "OPEN"
    assert client.get(case, headers=owner).status_code == 404
    assert client.get("/v1/complaints", headers=tenant).json()["items"][0]["id"] == ident
    queue = client.get("/v1/moderation/complaints", headers=moderator)
    verify_contract("/v1/moderation/complaints", "GET", queue)
    assert queue.json()["items"][0]["id"] == ident
    assert client.get(f"{path}/contract/pdf?kind=INITIAL", headers=moderator).status_code == 200
    assert client.get(f"{path}/payment/operations", headers=moderator).status_code == 200
    assert client.get(f"{path}/payment", headers=moderator).status_code == 404

    refund = {"action": "REFUND_BOOKING", "reason": "Проверено модератором"}
    assert client.post(f"{case}/decision", headers=tenant, json=refund).status_code == 403
    decided = client.post(f"{case}/decision", headers=moderator, json=refund)
    assert decided.status_code == 201, decided.text
    verify_contract("/v1/complaints/{id}/decision", "POST", decided, identifier=ident)
    assert client.get(decided.headers["Location"], headers=tenant).json() == decided.json()
    assert client.get(path, headers=tenant).json()["status"] == "CANCELLED"
    assert client.get(f"{path}/payment", headers=owner).json()["status"] == "REFUNDED"
    assert client.get(f"{path}/contract/pdf?kind=INITIAL", headers=moderator).status_code == 404
    assert client.get(f"{path}/contract/pdf?kind=INITIAL", headers=owner).status_code == 200
    assert client.post(f"{case}/decision", headers=moderator, json=refund).status_code == 409

    listing_case = client.post(
        "/v1/complaints", headers=tenant, json=reason_for("listing", listing_id)
    )
    assert listing_case.status_code == 201
    outcome = client.post(
        listing_case.headers["Location"] + "/decision",
        headers=moderator,
        json={"action": "HIDE_LISTING", "reason": "Исправить описание"},
    )
    assert outcome.status_code == 201, outcome.text
    assert client.get(listing).status_code == 404
    assert (
        client.post(f"{listing}/visibility", headers=owner, json={"action": "restore"}).status_code
        == 409
    )
    permission = client.post(
        f"{listing}/restoration-permissions",
        headers=moderator,
        json={"reason": "Причина устранена"},
    )
    assert permission.status_code == 201, permission.text
    assert client.get(permission.headers["Location"], headers=owner).json() == permission.json()
    assert client.get(listing).status_code == 404
    assert (
        client.post(f"{listing}/visibility", headers=owner, json={"action": "restore"}).status_code
        == 200
    )
    assert client.get(listing).status_code == 200

    account_case = client.post(
        "/v1/complaints", headers=tenant, json=reason_for("account", owner_id)
    )
    assert account_case.status_code == 201, account_case.text
    outcome = client.post(
        account_case.headers["Location"] + "/decision",
        headers=moderator,
        json={"action": "BLOCK_ACCOUNT", "reason": "Учебная причина"},
    )
    assert outcome.status_code == 201, outcome.text
    assert client.get(listing).status_code == 404
    assert client.get(path, headers=owner).status_code == 200
    assert (
        client.post(
            f"{listing}/restoration-permissions",
            headers=moderator,
            json={"reason": "Блокировка ещё действует"},
        ).status_code
        == 409
    )
    unblocked = client.post(
        f"/v1/accounts/{owner_id}/unblocking-decisions",
        headers=moderator,
        json={"reason": "Причина устранена"},
    )
    assert unblocked.status_code == 201, unblocked.text
    assert client.get(unblocked.headers["Location"], headers=owner).json() == unblocked.json()
    assert client.get(unblocked.headers["Location"], headers=stranger).status_code == 404
    assert client.get(listing).status_code == 404
    assert (
        client.post(f"{listing}/visibility", headers=owner, json={"action": "restore"}).status_code
        == 409
    )

    # Keep the approval separate from unblocking; restoration is explicit.
    allowed_again = client.post(
        f"{listing}/restoration-permissions", headers=moderator, json={"reason": "Проверено"}
    )
    assert allowed_again.status_code == 201, allowed_again.text
    assert (
        client.post(f"{listing}/visibility", headers=owner, json={"action": "restore"}).status_code
        == 200
    )

    asyncio.run(
        sql(
            """
        UPDATE listing_versions SET latitude=54.98,longitude=73.37
        WHERE listing_id=$1
        """,
            listing_id,
        )
    )
    query = client.get(listing).json()["address"]
    coords = client.get("/v1/geocoding-results", headers=tenant, params={"query": query})
    assert coords.status_code == 200
    verify_contract("/v1/geocoding-results", "GET", coords)
    assert coords.json()["items"] == [{"address": query, "latitude": 54.98, "longitude": 73.37}]
    assert client.get("/v1/geocoding-results", params={"query": query}).status_code == 401
    assert (
        client.get(
            "/v1/geocoding-results", headers=tenant, params={"query": "несуществующий адрес"}
        ).json()["items"]
        == []
    )

    second = client.post(
        "/v1/bookings",
        headers={**tenant, "Idempotency-Key": str(uuid4())},
        json={
            "listing_id": listing_id,
            "rental_type": "daily",
            "start_date": "2032-01-20",
            "end_date": "2032-01-21",
        },
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]
    second_path = f"/v1/bookings/{second_id}"
    assert client.post(f"{second_path}/confirmation", headers=owner).status_code == 201
    assert asyncio.run(process_one(connections, resolve_font(None)))
    assert client.post(f"{second_path}/payment", headers=tenant).status_code == 201
    held = client.post("/v1/complaints", headers=tenant, json=reason_for("booking", second_id))
    assert held.status_code == 201
    asyncio.run(
        sql(
            """
        UPDATE bookings SET status='SIGNED',
            checkin_at=clock_timestamp()-interval '25 hours',
            checkout_at=clock_timestamp()-interval '1 minute'
        WHERE id=$1
        """,
            second_id,
        )
    )
    assert asyncio.run(advance_one(connections))
    assert client.get(second_path, headers=owner).json()["status"] == "COMPLETED"
    assert client.get(f"{second_path}/payment", headers=owner).json()["status"] == "HELD"
    assert not asyncio.run(advance_one(connections))
    assert (
        client.post(
            held.headers["Location"] + "/decision",
            headers=moderator,
            json={"action": "REJECT", "reason": "Нет оснований"},
        ).status_code
        == 201
    )
    assert asyncio.run(advance_one(connections))
    assert client.get(f"{second_path}/payment", headers=owner).json()["status"] == "PAID_OUT"
    after_payout = client.post(
        "/v1/complaints", headers=tenant, json=reason_for("booking", second_id)
    )
    assert after_payout.status_code == 201
    reversed_payment = client.post(
        after_payout.headers["Location"] + "/decision", headers=moderator, json=refund
    )
    assert reversed_payment.status_code == 201, reversed_payment.text
    assert client.get(second_path, headers=owner).json()["status"] == "COMPLETED"
    assert client.get(f"{second_path}/payment", headers=owner).json()["status"] == "REFUNDED"
    posted = client.get(f"{second_path}/payment/operations", headers=owner).json()["items"]
    by_type = {row["operation"]: row["amount"] for row in posted}
    assert by_type["PAYOUT"] == by_type["REVERSE_PAYOUT"]
    assert by_type["COMMISSION"] == by_type["REVERSE_COMMISSION"]
    assert by_type["REFUND"] == by_type["HOLD"]
