"""Private archive and durable worker through HTTP against PostgreSQL."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

import asyncpg
from fastapi.testclient import TestClient
from test_v1_accounts import ORIGIN, REGISTRATION, ROOT, SIGNING_SECRET, verify_contract
from test_v1_accounts import accounts_client as accounts_client

from rental_app.app import create_app
from rental_app.config import Settings
from rental_app.contracts.pdf_jobs import process_one
from rental_app.contracts.pdf_render import PdfKind, resolve_font
from rental_app.contracts.postgres import PostgresContracts

LANDLORD = UUID("00000000-0000-4000-8000-000000000002")
LISTING = "00000000-0000-4000-8000-000000000101"


def test_pdf_completed_through_real_worker_and_retried(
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

    def login(email: str) -> dict[str, str]:
        result = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert result.status_code == 200
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    asyncio.run(execute((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")))
    renter_email = "renter@example.net"
    stranger_email = "stranger@example.net"
    for email in (renter_email, stranger_email):
        assert client.post("/v1/accounts", json={**REGISTRATION, "email": email}).status_code == 201
    asyncio.run(
        execute(
            """
            UPDATE accounts SET email = 'landlord@example.net',
                password_hash = (SELECT password_hash FROM accounts WHERE email = $2)
            WHERE id = $1
            """,
            LANDLORD,
            renter_email,
        )
    )
    tenant = login(renter_email)
    owner = login("landlord@example.net")
    stranger = login(stranger_email)
    booked = client.post(
        "/v1/bookings",
        headers={**tenant, "Idempotency-Key": "document-queue"},
        json={
            "listing_id": LISTING,
            "rental_type": "daily",
            "start_date": "2032-01-10",
            "end_date": "2032-01-13",
        },
    )
    assert booked.status_code == 201, booked.text
    item = booked.headers["Location"]
    reference = UUID(item.rsplit("/", 1)[1])
    metadata = item + "/contract"
    download = metadata + "/pdf"
    retry = metadata + "/pdf-generations"
    initial_query = {"kind": "INITIAL"}
    assert client.get(download, headers=tenant, params=initial_query).status_code == 404
    assert client.post(item + "/confirmation", headers=owner).status_code == 201
    assert client.get(download, params=initial_query).status_code == 401
    assert client.get(download, headers=stranger, params=initial_query).status_code == 404
    assert client.get(download, headers=tenant, params=initial_query).status_code == 409
    assert client.post(retry, headers=tenant, json=initial_query).status_code == 409

    def broken_render(snapshot: str, kind: PdfKind, marks: str | None, font: Path) -> bytes:
        raise OSError("test-only rendering error")

    async def fail_local_cycle() -> tuple[UUID, datetime]:
        async with connections() as connection:
            row = await connection.fetchrow(
                """
                SELECT p.id, b.deadline_at FROM bookings AS b
                JOIN rental_agreements AS a ON a.booking_id = b.id
                JOIN contract_versions AS v ON v.contract_id = a.id
                JOIN pdf_generations AS p ON p.contract_version_id = v.id
                WHERE b.id = $1 AND p.kind = 'INITIAL'
                """,
                reference,
            )
            assert row is not None
            for index, wait in enumerate((10, 30, 60, 60)):
                await connection.execute(
                    "UPDATE pdf_generations SET next_attempt_at = now() WHERE id = $1", row["id"]
                )
                assert await process_one(connections, resolve_font(None), render=broken_render)
                attempt = await connection.fetchrow(
                    """
                    SELECT status, attempt_count, next_attempt_at - clock_timestamp() AS delay
                    FROM pdf_generations WHERE id = $1
                    """,
                    row["id"],
                )
                assert attempt is not None
                assert attempt["attempt_count"] == index + 1
                assert wait - 1 < attempt["delay"].total_seconds() <= wait
                assert attempt["status"] == ("FAILED" if index == 3 else "GENERATING")
            return row["id"], row["deadline_at"]

    job_id, expires = asyncio.run(fail_local_cycle())
    assert client.post(retry, headers=stranger, json=initial_query).status_code == 404
    asyncio.run(
        execute("UPDATE bookings SET deadline_at = clock_timestamp() WHERE id = $1", reference)
    )
    assert client.post(retry, headers=tenant, json=initial_query).status_code == 409
    asyncio.run(execute("UPDATE bookings SET deadline_at = $2 WHERE id = $1", reference, expires))
    retried = client.post(retry, headers=tenant, json=initial_query)
    assert retried.status_code == 202, retried.text
    assert retried.headers["Location"] == metadata
    assert retried.json() == {"id": str(job_id), "kind": "INITIAL", "status": "GENERATING"}
    verify_contract(
        "/v1/bookings/{id}/contract/pdf-generations", "POST", retried, identifier=str(reference)
    )
    assert client.post(retry, headers=owner, json=initial_query).status_code == 409

    def wait_pdf(kind: PdfKind) -> bytes:
        stop_at = monotonic() + 8
        while monotonic() < stop_at:
            got = client.get(download, headers=owner, params={"kind": kind})
            if got.status_code == 200:
                assert got.headers["Content-Type"] == "application/pdf"
                assert got.headers["Cache-Control"] == "no-store"
                assert "attachment" in got.headers["Content-Disposition"]
                assert got.content.startswith(b"%PDF-")
                return got.content
            assert got.status_code == 409, got.text
            sleep(0.1)
        raise AssertionError("PDF worker did not finish in the local test window")

    application = create_app(
        Settings(
            jwt_signing_secret=SIGNING_SECRET,
            auth_allowed_origins=(ORIGIN,),
            environment="production",
            local_pdf_worker_enabled=True,
        )
    )
    with TestClient(application, base_url=ORIGIN):
        initial_pdf = wait_pdf("INITIAL")
        assert client.get(metadata, headers=tenant).json()["initial"] == {
            "status": "READY",
            "attempts": 5,
        }

        async def sign_instead_of_waiting_for_signature_slice() -> None:
            async with connections() as connection, connection.transaction():
                assert (
                    await connection.fetchval(
                        "SELECT deadline_at FROM bookings WHERE id = $1", reference
                    )
                    == expires
                )
                assert (
                    await connection.fetchval(
                        "SELECT file_digest FROM pdf_generations WHERE id = $1", job_id
                    )
                    == sha256(initial_pdf).hexdigest()
                )
                now = datetime.now(UTC)
                await connection.execute(
                    "UPDATE bookings SET status = 'SIGNED' WHERE id = $1", reference
                )
                contracts = PostgresContracts(connection)
                await contracts.start_final(reference, now - timedelta(minutes=1), now, now)
                # Duplicate integration calls retain the one originally frozen FINAL job.
                await contracts.start_final(reference, now, now, now)

        asyncio.run(sign_instead_of_waiting_for_signature_slice())
        assert wait_pdf("FINAL") != initial_pdf
    assert client.get(download, headers=owner, params=initial_query).content == initial_pdf
    assert client.get(download, headers=stranger, params={"kind": "FINAL"}).status_code == 404
