"""Actual signing flow, test-only local code delivery and terminal PDF."""

import asyncio
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
from fastapi.testclient import TestClient
from test_v1_accounts import REGISTRATION, ROOT, SIGNING_SECRET, accounts_client, verify_contract

from rental_app.bookings.lifecycle import advance_one
from rental_app.contracts.code_delivery import deliver_one
from rental_app.contracts.pdf_jobs import process_one
from rental_app.contracts.pdf_render import resolve_font
from rental_app.contracts.signatures import CodeSecrets

__all__ = ["accounts_client"]


def test_two_parties_sign_then_settle_and_complete(
    accounts_client: tuple[str, TestClient], tmp_path: Path
) -> None:
    dsn, client = accounts_client

    @asynccontextmanager
    async def connections() -> AsyncIterator[asyncpg.Connection]:
        connection = await asyncpg.connect(dsn)
        try:
            yield connection
        finally:
            await connection.close()

    async def update(statement: str, *args: object) -> None:
        async with connections() as connection:
            await connection.execute(statement, *args)

    def authorize(email: str) -> dict[str, str]:
        result = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert result.status_code == 200
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    renter_email, owner_email = "signed-renter@example.net", "signed-owner@example.net"
    assert (
        client.post("/v1/accounts", json={**REGISTRATION, "email": renter_email}).status_code == 201
    )
    asyncio.run(update((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")))
    asyncio.run(
        update(
            """
        UPDATE accounts SET email = $1,
            password_hash = (SELECT password_hash FROM accounts WHERE email = $2)
        WHERE id = '00000000-0000-4000-8000-000000000002'
        """,
            owner_email,
            renter_email,
        )
    )

    renter, owner = authorize(renter_email), authorize(owner_email)
    created = client.post(
        "/v1/bookings",
        headers={**renter, "Idempotency-Key": str(uuid4())},
        json={
            "listing_id": "00000000-0000-4000-8000-000000000101",
            "rental_type": "daily",
            "start_date": "2032-01-14",
            "end_date": "2032-01-15",
        },
    )
    assert created.status_code == 201, created.text
    booking_id = created.json()["id"]
    booking = f"/v1/bookings/{booking_id}"
    assert client.post(f"{booking}/confirmation", headers=owner).status_code == 201

    font = resolve_font(None)
    assert asyncio.run(process_one(connections, font))
    assert client.post(f"{booking}/payment", headers=renter).status_code == 201

    signatures = f"{booking}/contract/signatures"
    code_request = f"{booking}/contract/signature-codes"
    before = client.get(signatures, headers=owner)
    verify_contract("/v1/bookings/{id}/contract/signatures", "GET", before, identifier=booking_id)
    version = before.json()["version_id"]
    assert before.json()["items"] == []
    assert client.post(code_request, headers=renter).status_code == 429

    secrets = CodeSecrets.from_server_secret(SIGNING_SECRET.get_secret_value())
    spool = tmp_path / "private-demo-mails"
    assert asyncio.run(deliver_one(connections, secrets, spool))
    assert asyncio.run(deliver_one(connections, secrets, spool))
    assert not asyncio.run(deliver_one(connections, secrets, spool))

    def read_codes() -> dict[str, str]:
        codes = {}
        for path in spool.glob("*.eml"):
            message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
            parsed = re.search(r"Code: ([0-9]{6})", message.get_payload())
            assert parsed is not None
            codes[str(message["To"])] = parsed.group(1)
            assert path.stat().st_mode & 0o077 == 0 or os.name == "nt"
        return codes

    codes = read_codes()
    assert set(codes) == {owner_email, renter_email}
    old_code = codes[renter_email]
    wrong = f"{(int(old_code) + 1) % 1_000_000:06d}"
    for _ in range(5):
        rejected = client.post(
            signatures, headers=renter, json={"version_id": version, "code": wrong}
        )
        assert rejected.status_code == 422
        assert rejected.json()["type"] == "/problems/invalid-signing-code"
    assert (
        client.post(
            signatures, headers=renter, json={"version_id": version, "code": old_code}
        ).status_code
        == 429
    )
    asyncio.run(
        update(
            """
        UPDATE signature_codes SET issued_at = issued_at - interval '61 seconds'
        WHERE account_id = (SELECT id FROM accounts WHERE email=$1)
        """,
            renter_email,
        )
    )
    queued = client.post(code_request, headers=renter)
    assert queued.status_code == 202 and queued.json() == {"delivery": "QUEUED"}
    verify_contract(
        "/v1/bookings/{id}/contract/signature-codes", "POST", queued, identifier=booking_id
    )
    for path in spool.glob("*.eml"):
        path.unlink()
    assert asyncio.run(deliver_one(connections, secrets, spool))
    fresh_code = read_codes()[renter_email]

    tenant_receipt = client.post(
        signatures, headers=renter, json={"version_id": version, "code": fresh_code}
    )
    assert tenant_receipt.status_code == 201, tenant_receipt.text
    verify_contract(
        "/v1/bookings/{id}/contract/signatures", "POST", tenant_receipt, identifier=booking_id
    )
    assert client.get(tenant_receipt.headers["Location"], headers=owner).json()["side"] == "tenant"
    assert client.get(booking, headers=owner).json()["status"] == "PAID"
    assert (
        client.post(
            signatures, headers=renter, json={"version_id": version, "code": fresh_code}
        ).status_code
        == 409
    )

    landlord_receipt = client.post(
        signatures, headers=owner, json={"version_id": version, "code": codes[owner_email]}
    )
    assert landlord_receipt.status_code == 201, landlord_receipt.text
    assert landlord_receipt.json()["side"] == "landlord"
    assert client.get(booking, headers=renter).json()["status"] == "SIGNED"
    assert asyncio.run(process_one(connections, font))
    final = client.get(f"{booking}/contract/pdf?kind=FINAL", headers=renter)
    assert final.headers["content-type"] == "application/pdf"
    assert final.content.startswith(b"%PDF-")

    async def times() -> tuple[datetime, datetime]:
        async with connections() as connection:
            row = await connection.fetchrow(
                "SELECT checkin_at, checkout_at FROM bookings WHERE id=$1", UUID(booking_id)
            )
        assert row is not None
        return row["checkin_at"], row["checkout_at"]

    checkin, checkout = asyncio.run(times())
    tick = timedelta(microseconds=1)
    payment = f"{booking}/payment"

    assert not asyncio.run(advance_one(connections, at=checkin - tick))
    assert client.get(payment, headers=renter).json()["status"] == "HELD"
    assert asyncio.run(advance_one(connections, at=checkin))
    assert client.get(booking, headers=owner).json()["status"] == "SIGNED"
    assert client.get(payment, headers=owner).json()["status"] == "PAID_OUT"
    assert not asyncio.run(advance_one(connections, at=checkin + tick))

    assert not asyncio.run(advance_one(connections, at=checkout - tick))
    assert client.get(booking, headers=owner).json()["status"] == "SIGNED"
    assert asyncio.run(advance_one(connections, at=checkout))
    assert client.get(booking, headers=renter).json()["status"] == "COMPLETED"
    assert not asyncio.run(advance_one(connections, at=checkout + tick))
    records = client.get(f"{payment}/operations", headers=owner).json()["items"]
    assert sorted(row["operation"] for row in records) == ["COMMISSION", "HOLD", "PAYOUT"]
