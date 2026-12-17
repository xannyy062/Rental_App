"""HTTP account/session checks against a disposable migrated PostgreSQL."""

import asyncio
import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import asyncpg
import jwt
import pytest
import schemathesis
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from httpx import Response
from hypothesis import given, settings
from pydantic import SecretStr
from schemathesis import checks
from sqlalchemy.engine import make_url

from rental_app.app import create_app
from rental_app.config import Settings

ROOT = Path(__file__).resolve().parents[1]
SIGNING_SECRET = SecretStr("integration-only-secret-" * 3)
ORIGIN = "https://rental.example.net"
REGISTRATION = {
    "email": "alice@example.net",
    "phone": "+70000000001",
    "display_name": "Alice",
    "password": "test-key-not-a-real-password",
}

CONTRACT = schemathesis.openapi.from_path(ROOT / "docs" / "api" / "openapi.yaml")
RESPONSE_CHECKS = [
    checks.status_code_conformance,
    checks.content_type_conformance,
    checks.response_headers_conformance,
    checks.response_schema_conformance,
]


def verify_contract(
    path: str, method: str, response: Response, *, identifier: str | None = None
) -> None:
    params = None if identifier is None else {"id": identifier}
    CONTRACT[path][method].Case(path_parameters=params).validate_response(
        response, checks=RESPONSE_CHECKS
    )


@pytest.fixture
def accounts_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, TestClient]]:
    dsn = os.getenv("ACCOUNTS_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set ACCOUNTS_TEST_DATABASE_URL to use a disposable PostgreSQL database")
    target = make_url(dsn)
    if target.drivername != "postgresql" or target.database != "rental_accounts_test":
        pytest.fail("The account test requires an isolated rental_accounts_test database")

    async def require_empty() -> None:
        connection = await asyncpg.connect(dsn)
        try:
            assert not await connection.fetchval("SELECT to_regclass('public.accounts')")
        finally:
            await connection.close()

    asyncio.run(require_empty())
    monkeypatch.setenv("DATABASE_URL", dsn)
    config = Config(str(ROOT / "alembic.ini"))
    command.upgrade(config, "head")
    try:
        app = create_app(
            Settings(
                jwt_signing_secret=SIGNING_SECRET,
                auth_allowed_origins=(ORIGIN,),
                environment="production",
            )
        )
        with TestClient(app, base_url=ORIGIN) as client:
            yield dsn, client
    finally:
        command.downgrade(config, "base")


def test_register_issue_rotate_and_revoke(accounts_client: tuple[str, TestClient]) -> None:
    dsn, client = accounts_client
    response = client.post("/v1/accounts", json={**REGISTRATION, "is_moderator": True})
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["errors"] == [{"field": "body.is_moderator", "code": "extra_forbidden"}]

    response = client.post("/v1/accounts", json=REGISTRATION)
    assert response.status_code == 201
    verify_contract("/v1/accounts", "POST", response)
    assert response.headers["Location"] == "/v1/accounts/me"
    assert response.json()["is_moderator"] is False
    assert "password" not in response.json()
    account_id = response.json()["id"]
    assert client.post("/v1/accounts", json=REGISTRATION).status_code == 409

    unauthorized = client.get("/v1/accounts/me", headers={"X-Request-Id": "test-no-token"})
    assert unauthorized.status_code == 401
    assert unauthorized.json()["request_id"] == unauthorized.headers["X-Request-Id"]
    assert unauthorized.headers["WWW-Authenticate"] == "Bearer"
    assert unauthorized.headers["X-Content-Type-Options"] == "nosniff"
    assert client.get("/docs").status_code == 404

    now = datetime.now(UTC)
    claims = {
        "sub": account_id,
        "jti": str(uuid4()),
        "typ": "access",
        "iss": "rental-app",
        "aud": "rental-app-access",
        "iat": now - timedelta(minutes=20),
        "exp": now - timedelta(minutes=1),
    }
    variants = [claims, {**claims, "typ": "refresh", "exp": now + timedelta(minutes=1)}]
    for invalid in variants:
        stripped = jwt.encode(invalid, SIGNING_SECRET.get_secret_value(), algorithm="HS256")
        refused = client.get("/v1/accounts/me", headers={"Authorization": f"Bearer {stripped}"})
        assert refused.status_code == 401

    auth = client.post(
        "/v1/auth/token",
        json={"email": REGISTRATION["email"], "password": REGISTRATION["password"]},
    )
    assert auth.status_code == 200
    verify_contract("/v1/auth/token", "POST", auth)
    assert auth.json()["expires_in"] == 900
    first_refresh = client.cookies["rental_refresh"]
    assert "Secure" in auth.headers["Set-Cookie"]
    assert "HttpOnly" in auth.headers["Set-Cookie"]
    bearer = {"Authorization": f"Bearer {auth.json()['access_token']}"}
    assert client.get("/v1/accounts/me", headers=bearer).json()["email"] == REGISTRATION["email"]
    assert (
        client.get(
            "/v1/accounts/me", headers={"Authorization": f"Bearer {first_refresh}"}
        ).status_code
        == 401
    )

    assert (
        client.post("/v1/auth/refresh", headers={"Origin": "https://other.example.net"}).status_code
        == 403
    )
    assert client.post("/v1/auth/refresh", headers={"Origin": ORIGIN}).status_code == 200
    newest_refresh = client.cookies["rental_refresh"]
    assert newest_refresh != first_refresh
    assert (
        client.post(
            "/v1/auth/refresh",
            headers={"Origin": ORIGIN, "Cookie": f"rental_refresh={first_refresh}"},
        ).status_code
        == 401
    )
    assert client.delete("/v1/auth/session", headers={"Origin": ORIGIN}).status_code == 204
    assert (
        client.post(
            "/v1/auth/refresh",
            headers={"Origin": ORIGIN, "Cookie": f"rental_refresh={newest_refresh}"},
        ).status_code
        == 401
    )
    assert client.get("/v1/accounts/me", headers=bearer).status_code == 200

    async def check_database() -> None:
        connection = await asyncpg.connect(dsn)
        try:
            encoded = await connection.fetchval("SELECT password_hash FROM accounts")
            assert isinstance(encoded, str) and encoded.startswith("$argon2id$")
            session_digests = await connection.fetch("SELECT token_digest FROM refresh_sessions")
            assert len(session_digests) == 2
            assert all(len(row["token_digest"]) == 64 for row in session_digests)
            assert all(row["token_digest"] != first_refresh for row in session_digests)
        finally:
            await connection.close()

    asyncio.run(check_database())


def test_shared_cookie_cannot_change_identity_on_renewal_or_logout(
    accounts_client: tuple[str, TestClient],
) -> None:
    _, client = accounts_client
    owner = client.post("/v1/accounts", json=REGISTRATION).json()["id"]
    credentials = {k: REGISTRATION[k] for k in ("email", "password")}
    denied = client.post(
        "/v1/auth/token", json=credentials, headers={"Origin": "https://other.example.net"}
    )
    assert denied.status_code == 403
    assert "set-cookie" not in denied.headers
    verify_contract("/v1/auth/token", "POST", denied)
    assert (
        client.post("/v1/auth/token", json=credentials, headers={"Origin": ORIGIN}).status_code
        == 200
    )
    stale = {"Origin": ORIGIN, "X-Expected-Account": str(uuid4())}
    for method, path in (("POST", "refresh"), ("DELETE", "session")):
        rejected = client.request(method, f"/v1/auth/{path}", headers=stale)
        assert rejected.status_code == 401
        assert "set-cookie" not in rejected.headers
    matching = {"Origin": ORIGIN, "X-Expected-Account": owner}
    assert client.post("/v1/auth/refresh", headers=matching).status_code == 200
    assert client.delete("/v1/auth/session", headers=matching).status_code == 204


def test_registration_has_a_separate_budget(accounts_client: tuple[str, TestClient]) -> None:
    _, client = accounts_client
    assert client.post("/v1/accounts", json=REGISTRATION).status_code == 201
    for _ in range(9):
        assert client.post("/v1/accounts", json=REGISTRATION).status_code == 409
    limited = client.post("/v1/accounts", json=REGISTRATION)
    verify_contract("/v1/accounts", "POST", limited)
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0
    credentials = {k: REGISTRATION[k] for k in ("email", "password")}
    assert client.post("/v1/auth/token", json=credentials).status_code == 200


def test_auth_errors_are_redacted_and_requests_are_limited(
    accounts_client: tuple[str, TestClient],
) -> None:
    _, client = accounts_client
    assert client.post("/v1/accounts", json=REGISTRATION).status_code == 201
    response = client.post(
        "/v1/auth/token",
        content="{",
        headers={"Content-Type": "application/json", "X-Request-Id": "bad-json"},
    )
    assert response.status_code == 400
    assert response.json()["request_id"] == "bad-json"
    marker = {"email": REGISTRATION["email"], "password": "obviously-wrong-password"}
    known = client.post("/v1/auth/token", json=marker).json()
    missing = client.post("/v1/auth/token", json={**marker, "email": "missing@example.net"}).json()
    assert {k: v for k, v in known.items() if k != "request_id"} == {
        k: v for k, v in missing.items() if k != "request_id"
    }
    assert marker["password"] not in str(known)
    for _ in range(8):
        assert client.post("/v1/auth/token", json=marker).status_code == 401
    limited = client.post("/v1/auth/token", json=marker)
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0


def test_versioned_bookings_persist_and_scope_access(
    accounts_client: tuple[str, TestClient],
) -> None:
    dsn, client = accounts_client

    async def execute(statement: str, *args: object) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            await connection.execute(statement, *args)
        finally:
            await connection.close()

    asyncio.run(execute((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")))

    def register_and_login(email: str) -> dict[str, str]:
        account = client.post("/v1/accounts", json={**REGISTRATION, "email": email})
        assert account.status_code == 201
        token = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert token.status_code == 200
        return {"Authorization": f"Bearer {token.json()['access_token']}"}

    actor = register_and_login("renter@example.net")
    stranger = register_and_login("stranger@example.net")
    intent = {
        "listing_id": "00000000-0000-4000-8000-000000000101",
        "start_date": "2032-01-10",
        "end_date": "2032-01-13",
        "rental_type": "daily",
    }
    key = {**actor, "Idempotency-Key": "reservation-first"}
    endpoint = "/v1/bookings"
    assert (
        client.post(endpoint, headers={"Idempotency-Key": "unauthorized"}, json=intent).status_code
        == 401
    )
    assert (
        client.post(endpoint, headers=key, json={**intent, "tenant_id": "not-allowed"}).status_code
        == 422
    )
    first = client.post(endpoint, headers=key, json=intent)
    assert first.status_code == 201, first.text
    verify_contract(endpoint, "POST", first)
    first_body = first.json()
    assert first_body["total_price"] == "7501.50"
    assert "private_address" not in first_body
    repeat = client.post(endpoint, headers=key, json=intent)
    assert repeat.status_code == 200
    verify_contract(endpoint, "POST", repeat)
    assert repeat.json() == first_body
    changed = client.post(endpoint, headers=key, json={**intent, "end_date": "2032-01-14"})
    assert changed.status_code == 422
    assert changed.json()["type"] == "/problems/idempotency-payload-mismatch"
    conflict = client.post(endpoint, headers={**actor, "Idempotency-Key": "different"}, json=intent)
    assert conflict.status_code == 409
    verify_contract(endpoint, "POST", conflict)
    assert conflict.json()["type"] == "/problems/dates-unavailable"

    location = first.headers["Location"]
    assert client.get(location, headers=stranger).status_code == 404
    pending = client.get(location, headers=actor)
    verify_contract("/v1/bookings/{id}", "GET", pending, identifier=first_body["id"])
    assert "private_address" not in pending.json()
    assert pending.json()["role"] == "tenant"
    assert pending.json()["can_cancel"] is True
    assert pending.json()["public_listing"]["address"] == "Demo Street 1"
    asyncio.run(
        execute("UPDATE bookings SET status = 'CONFIRMED' WHERE id = $1::uuid", first_body["id"])
    )
    assert "private_address" not in client.get(location, headers=actor).json()
    asyncio.run(
        execute("UPDATE bookings SET confirmed_at = now() WHERE id = $1::uuid", first_body["id"])
    )
    assert "private_address" in client.get(location, headers=actor).json()
    # NFR-03: 10 private operations x two classes of non-participant.
    operations = (
        ("GET", ""),
        ("GET", "/status-changes"),
        ("GET", f"/status-changes/{uuid4()}"),
        ("GET", "/payment"),
        ("GET", "/payment/operations"),
        ("GET", "/contract"),
        ("GET", "/contract/pdf?kind=INITIAL"),
        ("GET", "/contract/signatures"),
        ("GET", f"/contract/signatures/{uuid4()}"),
        ("POST", "/confirmation"),
    )
    for method, suffix in operations:
        for actor_headers, status in (({}, 401), (stranger, 404)):
            denied = client.request(method, f"{location}{suffix}", headers=actor_headers)
            assert denied.status_code == status, (method, suffix, denied.text)
            assert "private_address" not in denied.json()
    assert client.get(location, headers=actor).json()["status"] == "CONFIRMED"

    adjacent = client.post(
        endpoint,
        headers={**actor, "Idempotency-Key": "reservation-next"},
        json={**intent, "start_date": "2032-01-13", "end_date": "2032-01-15"},
    )
    assert adjacent.status_code == 201
    page1 = client.get(endpoint, headers=actor, params={"limit": 1})
    assert page1.status_code == 200, page1.text
    verify_contract(endpoint, "GET", page1)
    assert [item["id"] for item in page1.json()["items"]] == [adjacent.json()["id"]]
    cursor = page1.json()["next_cursor"]
    page2 = client.get(endpoint, headers=actor, params={"limit": 1, "cursor": cursor})
    assert [item["id"] for item in page2.json()["items"]] == [first_body["id"]]
    assert page2.json()["next_cursor"] is None
    assert client.get(endpoint, headers=stranger, params={"cursor": cursor}).status_code == 422
    assert client.get(endpoint, headers=stranger).json() == {"items": [], "next_cursor": None}
    asyncio.run(
        execute("UPDATE listings SET moderator_hidden = true WHERE id = $1", intent["listing_id"])
    )
    hidden = client.get(location, headers=actor)
    assert hidden.status_code == 200 and "public_listing" not in hidden.json()
    assert hidden.json()["total_price"] == first_body["total_price"]
    assert "private_address" in hidden.json()


def test_v1_route_parity() -> None:
    app = create_app(
        Settings(
            database_url="postgresql://test:test@localhost:5432/test",
            jwt_signing_secret=SIGNING_SECRET,
        )
    )
    methods = {"get", "post", "put", "patch", "delete", "head", "options"}
    actual = {
        (path, method)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/v1/")
        for method in operations
        if method in methods
    }
    expected = {
        (path, method)
        for path, operations in CONTRACT.raw_schema["paths"].items()
        for method in operations
        if method in methods
    }
    assert actual == expected
    resources = (ROOT / "docs" / "api" / "resources.md").read_text(encoding="utf-8")
    design = {
        (path, method.lower())
        for method, path in re.findall(
            r"`(GET|POST|PUT|DELETE|PATCH)`\s*\|\s*`(/v1/[^`]+)`", resources
        )
    }
    assert design <= expected, sorted(design - expected)
    for path, method in expected:
        operation = CONTRACT.raw_schema["paths"][path][method]
        success = [
            reply for code, reply in operation["responses"].items() if str(code).startswith("2")
        ]
        assert success
        for reply in success:
            assert any(
                "example" in definition or "examples" in definition
                for definition in reply.get("content", {}).values()
            ) or not reply.get("content")
        if operation.get("security", CONTRACT.raw_schema["security"]):
            assert "401" in operation["responses"]


def test_schemathesis_generated_booking_reads(accounts_client: tuple[str, TestClient]) -> None:
    _, client = accounts_client
    user = REGISTRATION["email"]
    assert client.post("/v1/accounts", json=REGISTRATION).status_code == 201
    token = client.post(
        "/v1/auth/token", json={"email": user, "password": REGISTRATION["password"]}
    ).json()["access_token"]
    actor = {"Authorization": f"Bearer {token}"}
    operation = CONTRACT["/v1/bookings"]["GET"]

    @settings(max_examples=12, deadline=None)
    @given(case=operation.as_strategy())
    def check(case: schemathesis.Case) -> None:
        response = client.get("/v1/bookings", params=case.query, headers=actor)
        case.validate_response(response, checks=RESPONSE_CHECKS)

    check()


def test_public_catalog_and_moderation_use_postgresql(
    accounts_client: tuple[str, TestClient],
) -> None:
    dsn, client = accounts_client
    listing_id = "00000000-0000-4000-8000-000000000101"
    original_version = "00000000-0000-4000-8000-000000000301"
    pending_version = "00000000-0000-4000-8000-000000000302"
    listing = f"/v1/listings/{listing_id}"
    ranges = {"start_date": "2032-01-09", "end_date": "2032-01-15"}
    queue = "/v1/moderation/listing-versions"

    async def execute(statement: str, *args: object) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            await connection.execute(statement, *args)
        finally:
            await connection.close()

    def register(email: str) -> dict[str, str]:
        account = client.post("/v1/accounts", json={**REGISTRATION, "email": email})
        assert account.status_code == 201
        token = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert token.status_code == 200
        return {"Authorization": f"Bearer {token.json()['access_token']}"}

    asyncio.run(execute((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")))
    renter = register("renter@example.net")
    reviewer = register("moderator@example.net")
    asyncio.run(
        execute("UPDATE accounts SET is_moderator = true WHERE email = $1", "moderator@example.net")
    )

    public = client.get(listing)
    assert public.status_code == 200, public.text
    verify_contract("/v1/listings/{id}", "GET", public, identifier=listing_id)
    assert public.json()["address"] == "Demo Street 1" and "private_address" not in public.json()
    search = client.get(
        "/v1/listings", params={"district": "demo", "max_rate": "2500.50", **ranges}
    )
    assert search.status_code == 200, search.text
    assert [item["id"] for item in search.json()["items"]] == [listing_id]
    assert client.get("/v1/listings", params={"max_rate": "2500.49"}).json()["items"] == []
    assert client.get(listing + "/availability", params=ranges).json() == {"periods": [ranges]}
    for kind, expected in (("daily", "15003.00"), ("monthly", "5806.45")):
        quote = client.get(listing + "/availability", params={**ranges, "rental_type": kind})
        assert quote.json()["total_price"] == expected
    reviews = client.get(listing + "/reviews")
    verify_contract("/v1/listings/{id}/reviews", "GET", reviews, identifier=listing_id)
    assert reviews.json()["review_count"] == 0

    reserved = client.post(
        "/v1/bookings",
        headers={**renter, "Idempotency-Key": "catalog-dates"},
        json={
            "listing_id": listing_id,
            "rental_type": "daily",
            "start_date": "2032-01-10",
            "end_date": "2032-01-13",
        },
    )
    assert reserved.status_code == 201
    occupied = client.get(listing + "/availability", params={**ranges, "rental_type": "daily"})
    assert "total_price" not in occupied.json()
    assert (
        client.get("/v1/listings", params={**ranges, "rental_type": "monthly"}).json()["items"]
        == []
    )
    assert client.get(listing + "/availability", params=ranges).json() == {
        "periods": [
            {"start_date": "2032-01-09", "end_date": "2032-01-10"},
            {"start_date": "2032-01-13", "end_date": "2032-01-15"},
        ]
    }
    assert client.get(queue).status_code == 401
    assert client.get(queue, headers=renter).status_code == 403
    assert client.get(queue, headers=reviewer).json()["items"] == []

    asyncio.run(
        execute(
            """
            INSERT INTO listing_versions (
                id, listing_id, version_number, moderation_status, public_address,
                private_address, district, rooms, description, rules
            )
            SELECT $2::uuid, listing_id, 2, 'PENDING_REVIEW', public_address,
                private_address, district, rooms, description, rules
            FROM listing_versions WHERE id = $1::uuid
            """,
            original_version,
            pending_version,
        )
    )
    assert client.get(listing).status_code == 404
    pending = client.get(queue, headers=reviewer).json()["items"]
    assert [x["id"] for x in pending] == [pending_version]
    operation = f"{listing}/versions/{pending_version}/moderation-decisions"
    assert client.post(operation, headers=renter, json={"outcome": "APPROVED"}).status_code == 403
    assert client.post(operation, headers=reviewer, json={"outcome": "REJECTED"}).status_code == 422
    decision = client.post(
        operation,
        headers=reviewer,
        json={"outcome": "CHANGES_REQUESTED", "reason": "Уточнить правила"},
    )
    assert decision.status_code == 201, decision.text
    location = decision.headers["Location"]
    assert client.get(location, headers=reviewer).json()["reason"] == "Уточнить правила"
    assert client.get(location, headers=renter).status_code == 404
    assert client.post(operation, headers=reviewer, json={"outcome": "APPROVED"}).status_code == 409
    assert client.get(listing).status_code == 404

    approved_version = "00000000-0000-4000-8000-000000000303"
    asyncio.run(
        execute(
            """
            INSERT INTO listing_versions (
                id, listing_id, version_number, moderation_status, public_address,
                private_address, district, rooms, description, rules
            )
            SELECT $2::uuid, listing_id, 3, 'PENDING_REVIEW', public_address,
                private_address, district, rooms, description, rules
            FROM listing_versions WHERE id = $1::uuid
            """,
            original_version,
            approved_version,
        )
    )
    asyncio.run(
        execute(
            """
            INSERT INTO rental_tariffs (id, listing_version_id, rental_type, rate, currency)
            SELECT gen_random_uuid(), $2::uuid, rental_type, rate, currency
            FROM rental_tariffs WHERE listing_version_id = $1::uuid
            """,
            original_version,
            approved_version,
        )
    )
    approve = client.post(
        f"{listing}/versions/{approved_version}/moderation-decisions",
        headers=reviewer,
        json={"outcome": "APPROVED"},
    )
    assert approve.status_code == 201
    assert client.get(listing).status_code == 200
    assert client.get(approve.headers["Location"], headers=reviewer).json()["outcome"] == "APPROVED"


def test_catalog_filters_by_current_amenities_and_public_rating(
    accounts_client: tuple[str, TestClient],
) -> None:
    dsn, client = accounts_client
    catalog = "/v1/listings"
    available = "00000000-0000-4000-8000-000000000101"
    owner = "00000000-0000-4000-8000-000000000002"
    unrated_owner = uuid4()
    second, partial, unrated = uuid4(), uuid4(), uuid4()

    async def seed_catalog() -> None:
        connection = await asyncpg.connect(dsn)
        try:
            for filename in ("seed-lr04-demo.sql", "seed-lr04-v1-catalog.sql"):
                await connection.execute((ROOT / "scripts" / filename).read_text(encoding="utf-8"))
            await connection.execute(
                """
                INSERT INTO accounts (id, email, phone, display_name, password_hash, status)
                SELECT $1, 'unrated@example.test', phone, display_name, password_hash, status
                FROM accounts WHERE id = $2::uuid;
                """,
                unrated_owner,
                owner,
            )
            await connection.execute(
                "UPDATE listings SET created_at='2031-12-02' WHERE id = $1::uuid", available
            )
            await connection.execute(
                """
                INSERT INTO listing_amenities (listing_version_id, amenity_id)
                SELECT v.id, a.id FROM listing_versions AS v CROSS JOIN amenities AS a
                WHERE v.listing_id = $1::uuid AND a.code IN ('wifi', 'parking')
                """,
                available,
            )
            for listing_id, landlord, day, versions in (
                (second, owner, 1, (["wifi", "parking"],)),
                (partial, owner, 3, (["wifi", "parking"], ["wifi"])),
                (unrated, unrated_owner, 4, (["wifi", "parking"],)),
            ):
                await connection.execute(
                    """
                    WITH unit AS (
                        INSERT INTO rental_units (
                            id, landlord_id, city, street, building, apartment, canonical_address
                        ) VALUES (gen_random_uuid(), $1::uuid, 'Omsk', 'Fixtures', $2, '1', $2)
                        RETURNING id
                    )
                    INSERT INTO listings (
                        id, availability_unit_id, landlord_id, visibility, created_at
                    )
                    SELECT $3, unit.id, $1, 'PUBLISHED', make_date(2031, 12, $4) FROM unit
                    """,
                    landlord,
                    f"{day}",
                    listing_id,
                    day,
                )
                for number, codes in enumerate(versions, 1):
                    version = uuid4()
                    await connection.execute(
                        """
                        INSERT INTO listing_versions (
                            id, listing_id, version_number, moderation_status, public_address,
                            private_address, district, rooms, description, rules
                        ) VALUES (
                            $1, $2, $3, 'APPROVED', 'Demo', 'Demo, apt 1', 'Demo', 1, 'Demo', ''
                        )
                        """,
                        version,
                        listing_id,
                        number,
                    )
                    await connection.execute(
                        """
                        INSERT INTO rental_tariffs (
                            id, listing_version_id, rental_type, rate, currency
                        )
                        VALUES (gen_random_uuid(), $1, 'daily', 2500.50, 'RUB')
                        """,
                        version,
                    )
                    await connection.execute(
                        """
                        INSERT INTO listing_amenities (listing_version_id, amenity_id)
                        SELECT $1, id FROM amenities WHERE code = ANY($2::text[])
                        """,
                        version,
                        codes,
                    )
            await connection.execute(
                """
                WITH finished AS (
                    INSERT INTO bookings (
                        id, listing_id, listing_version_id, availability_unit_id, tenant_id,
                        landlord_id, start_date, end_date, status, total_price, currency,
                        rental_terms, rental_tariff_id, deadline_at, checkin_at, checkout_at,
                        created_at
                    )
                    SELECT gen_random_uuid(), l.id, v.id, l.availability_unit_id, tenant.id,
                        l.landlord_id, DATE '2031-11-01', DATE '2031-11-02', 'COMPLETED',
                        t.rate, t.currency, '{}'::jsonb, t.id, '2031-11-01', '2031-11-01',
                        '2031-11-02', '2031-10-30'
                    FROM listings AS l JOIN listing_versions AS v ON v.listing_id = l.id
                    JOIN rental_tariffs AS t ON t.listing_version_id = v.id
                    CROSS JOIN accounts AS tenant CROSS JOIN generate_series(1, 3)
                    WHERE l.id = $1::uuid AND t.rental_type = 'daily'
                        AND tenant.email = 'tenant@example.test'
                    RETURNING id, tenant_id, landlord_id
                )
                INSERT INTO reviews (id, booking_id, author_id, recipient_id, rating)
                SELECT gen_random_uuid(), id, tenant_id, landlord_id,
                    CASE WHEN row_number() OVER (ORDER BY id) = 1 THEN 4 ELSE 5 END
                FROM finished
                """,
                available,
            )
        finally:
            await connection.close()

    def listing_ids(response: Response) -> list[str]:
        assert response.status_code == 200, response.text
        return [row["id"] for row in response.json()["items"]]

    asyncio.run(seed_catalog())
    both = [("amenity", "wifi"), ("amenity", "parking")]
    all_filters = [*both, ("min_rating", "4.67")]
    assert client.get(f"/v1/accounts/{owner}/reviews").json()["average_rating"] == 4.67
    assert listing_ids(client.get(catalog)) == [str(unrated), str(partial), available, str(second)]
    assert listing_ids(client.get(catalog, params=both)) == [str(unrated), available, str(second)]
    matching = client.get(catalog, params=all_filters)
    verify_contract(catalog, "GET", matching)
    assert listing_ids(matching) == [available, str(second)]
    assert listing_ids(client.get(catalog, params={"min_rating": "4.68"})) == []
    assert listing_ids(client.get(catalog, params={"amenity": "not_in_directory"})) == []

    dates = [("start_date", "2032-01-09"), ("end_date", "2032-01-15")]
    assert listing_ids(client.get(catalog, params=[*all_filters, *dates])) == [available]

    page = client.get(catalog, params=[*both, ("min_rating", "4"), ("limit", "1")])
    assert listing_ids(page) == [available]
    cursor = page.json()["next_cursor"]
    assert cursor
    equivalent = [*reversed(both), ("amenity", "parking"), ("min_rating", "4.0")]
    assert listing_ids(client.get(catalog, params=[*equivalent, ("cursor", cursor)])) == [
        str(second)
    ]
    for changed in ([both[0], ("min_rating", "4")], [*both, ("min_rating", "4.25")]):
        refused_cursor = client.get(catalog, params=[*changed, ("cursor", cursor)])
        assert refused_cursor.status_code == 422
        assert {"field": "query.cursor", "code": "invalid_cursor"} in refused_cursor.json()[
            "errors"
        ]

    invalid_filters = (
        [("amenity", "")],
        [("amenity", "Wi-Fi")],
        [("amenity", "wifi")] * 21,
        [("min_rating", "0.99")],
        [("min_rating", "5.01")],
        [("min_rating", "4.671")],
        [("min_rating", "not-a-rating")],
    )
    for params in invalid_filters:
        refused = client.get(catalog, params=params)
        assert refused.status_code == 422, (params, refused.text)
        verify_contract(catalog, "GET", refused)


def test_rejection_commits_expiration_or_releases_dates_with_known_history(
    accounts_client: tuple[str, TestClient],
) -> None:
    dsn, client = accounts_client
    listing_id = "00000000-0000-4000-8000-000000000101"
    landlord = "00000000-0000-4000-8000-000000000002"

    async def execute(statement: str, *args: object) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            await connection.execute(statement, *args)
        finally:
            await connection.close()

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
    # Give the synthetic catalog owner a valid test credential without putting it in the seed.
    asyncio.run(
        execute(
            """
            UPDATE accounts SET email = 'landlord@example.net',
                password_hash = (SELECT password_hash FROM accounts WHERE email = $2)
            WHERE id = $1::uuid
            """,
            landlord,
            renter_email,
        )
    )
    tenant = login(renter_email)
    unrelated = login(stranger_email)
    owner = login("landlord@example.net")

    def book(key: str, start: str = "2032-01-10", end: str = "2032-01-13") -> str:
        created = client.post(
            "/v1/bookings",
            headers={**tenant, "Idempotency-Key": key},
            json={
                "listing_id": listing_id,
                "rental_type": "daily",
                "start_date": start,
                "end_date": end,
            },
        )
        assert created.status_code == 201, created.text
        return created.headers["Location"]

    first = book("before-rejection")
    assert client.get(first + "/status-changes", headers=unrelated).status_code == 404
    assert client.post(first + "/rejection", headers=unrelated).status_code == 404
    assert client.post(first + "/rejection", headers=tenant).status_code == 403
    rejected = client.post(first + "/rejection", headers=owner)
    assert rejected.status_code == 201, rejected.text
    change = rejected.headers["Location"]
    assert client.get(change, headers=tenant).json()["new_status"] == "REJECTED"
    assert client.get(change, headers=unrelated).status_code == 404
    assert client.post(first + "/rejection", headers=owner).status_code == 409
    history = client.get(first + "/status-changes", headers=owner).json()
    assert [entry["new_status"] for entry in history["items"]] == ["PENDING", "REJECTED"]

    expired = book("after-rejection")
    asyncio.run(
        execute(
            "UPDATE bookings SET deadline_at = clock_timestamp() WHERE id = $1::uuid",
            expired.rsplit("/", 1)[1],
        )
    )
    assert client.post(expired + "/rejection", headers=owner).status_code == 409
    assert client.get(expired, headers=tenant).json()["status"] == "EXPIRED"
    history = client.get(expired + "/status-changes", headers=tenant).json()
    assert [entry["new_status"] for entry in history["items"]] == ["PENDING", "EXPIRED"]
    third = book("after-expiration")
    assert third != expired
    assert client.get(third + "/contract", headers=tenant).status_code == 404
    assert client.post(third + "/confirmation", headers=unrelated).status_code == 404
    assert client.post(third + "/confirmation", headers=tenant).status_code == 403
    confirmed = client.post(third + "/confirmation", headers=owner)
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["new_status"] == "CONFIRMED"
    assert client.get(third, headers=tenant).json()["private_address"].endswith("apt 1")
    contract = client.get(third + "/contract", headers=tenant)
    assert contract.status_code == 200 and contract.json()["initial"] == {
        "status": "GENERATING",
        "attempts": 0,
    }
    assert contract.json()["final"] is None
    assert "private_address" not in contract.json()
    assert client.get(third + "/contract", headers=unrelated).status_code == 404
    assert client.post(third + "/confirmation", headers=owner).status_code == 409

    async def verify_job(identifier: str) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            assert await connection.fetchval(
                """
                SELECT deadline_at = least(confirmed_at + interval '24 hours', checkin_at)
                FROM bookings WHERE id = $1::uuid
                """,
                identifier,
            )
            assert await connection.fetchval(
                "SELECT active FROM blocked_periods WHERE booking_id = $1::uuid", identifier
            )
            saved = await connection.fetchrow(
                """
                SELECT p.status, p.attempt_count, v.content_digest,
                    v.snapshot->>'private_address' AS private_address
                FROM rental_agreements a JOIN contract_versions v ON v.contract_id = a.id
                    JOIN pdf_generations p ON p.contract_version_id = v.id
                WHERE a.booking_id = $1::uuid
                """,
                identifier,
            )
            assert saved is not None
            assert saved["status"] == "GENERATING" and saved["attempt_count"] == 0
            assert saved["private_address"].endswith("apt 1") and len(saved["content_digest"]) == 64
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM outbox_events WHERE aggregate_id=$1::uuid "
                    "AND event_type='BookingConfirmed' AND published_at IS NULL",
                    identifier,
                )
                == 1
            )
        finally:
            await connection.close()

    asyncio.run(verify_job(third.rsplit("/", 1)[1]))
    fourth = book("with-failed-job", "2032-01-13", "2032-01-15")
    # Inject a disposable test-only write failure and check the whole transition rolls back.
    asyncio.run(
        execute(
            "ALTER TABLE pdf_generations ADD CONSTRAINT injected_pdf_failure "
            "CHECK (false) NOT VALID"
        )
    )
    assert client.post(fourth + "/confirmation", headers=owner).status_code == 503
    assert client.get(fourth, headers=tenant).json()["status"] == "PENDING"
    assert client.get(fourth + "/contract", headers=tenant).status_code == 404
    events = client.get(fourth + "/status-changes", headers=tenant).json()["items"]
    assert [entry["new_status"] for entry in events] == ["PENDING"]

    # Failure precisely at the outbox insert must roll back the already prepared PDF job.
    asyncio.run(execute("ALTER TABLE pdf_generations DROP CONSTRAINT injected_pdf_failure"))
    asyncio.run(
        execute(
            "ALTER TABLE outbox_events ADD CONSTRAINT injected_outbox_failure "
            "CHECK (false) NOT VALID"
        )
    )
    assert client.post(fourth + "/confirmation", headers=owner).status_code == 503
    assert client.get(fourth, headers=tenant).json()["status"] == "PENDING"
    assert client.get(fourth + "/contract", headers=tenant).status_code == 404
    events = client.get(fourth + "/status-changes", headers=tenant).json()["items"]
    assert [entry["new_status"] for entry in events] == ["PENDING"]

    async def verify_no_event() -> None:
        connection = await asyncpg.connect(dsn)
        try:
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM outbox_events WHERE aggregate_id=$1::uuid",
                    fourth.rsplit("/", 1)[1],
                )
                == 0
            )
        finally:
            await connection.close()

    asyncio.run(verify_no_event())


def test_owner_inventory_visibility_and_amenities(
    accounts_client: tuple[str, TestClient],
) -> None:
    dsn, client = accounts_client
    listing_id = "00000000-0000-4000-8000-000000000101"
    landlord = "00000000-0000-4000-8000-000000000002"
    listing = f"/v1/listings/{listing_id}"
    versions = f"/v1/accounts/me/listings/{listing_id}/versions"
    inventory = "/v1/accounts/me/listings"
    visibility = listing + "/visibility"

    async def execute(statement: str, *args: object) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            await connection.execute(statement, *args)
        finally:
            await connection.close()

    def login(email: str) -> dict[str, str]:
        result = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert result.status_code == 200
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    for fixture in ("seed-lr04-demo.sql", "seed-lr04-v1-catalog.sql"):
        asyncio.run(execute((ROOT / "scripts" / fixture).read_text(encoding="utf-8")))
    directory = client.get("/v1/amenities")
    verify_contract("/v1/amenities", "GET", directory)
    assert [item["code"] for item in directory.json()["items"]] == ["kitchen", "parking", "wifi"]

    assert client.post("/v1/accounts", json=REGISTRATION).status_code == 201
    asyncio.run(
        execute(
            """
            UPDATE accounts SET email = 'landlord@example.net',
                password_hash = (SELECT password_hash FROM accounts WHERE email = $2)
            WHERE id = $1::uuid
            """,
            landlord,
            REGISTRATION["email"],
        )
    )
    owner, stranger = login("landlord@example.net"), login(REGISTRATION["email"])
    assert client.get(inventory).status_code == 401
    assert client.get(inventory, headers=owner, params={"limit": 0}).status_code == 422
    page = client.get(inventory, headers=owner)
    verify_contract(inventory, "GET", page)
    assert [item["id"] for item in page.json()["items"]] == [listing_id]
    assert client.get(inventory, headers=stranger).json()["items"] == []
    assert client.get(versions, headers=stranger).status_code == 404
    assert client.get(versions, headers=owner).json()["items"][0]["decision"] is None
    assert client.post(visibility, headers=stranger, json={"action": "hide"}).status_code == 404

    hidden = client.post(visibility, headers=owner, json={"action": "hide", "reason": "Ремонт"})
    assert hidden.status_code == 200 and hidden.json()["visibility"] == "HIDDEN"
    assert client.get(listing).status_code == 404
    assert client.post(visibility, headers=owner, json={"action": "hide"}).status_code == 200
    restored = client.post(visibility, headers=owner, json={"action": "restore"})
    assert restored.status_code == 200 and restored.json()["visibility"] == "PUBLISHED"
    assert client.get(listing).status_code == 200

    asyncio.run(
        execute(
            "UPDATE listings SET moderator_hidden = true, visibility = 'HIDDEN' "
            "WHERE id = $1::uuid",
            listing_id,
        )
    )
    assert client.post(visibility, headers=owner, json={"action": "restore"}).status_code == 409
    assert client.get(listing).status_code == 404

    async def verify_history() -> None:
        connection = await asyncpg.connect(dsn)
        try:
            rows = await connection.fetch(
                "SELECT outcome,reason FROM listing_visibility_decisions ORDER BY created_at,id"
            )
            assert [tuple(row) for row in rows] == [("HIDE", "Ремонт"), ("RESTORE", None)]
        finally:
            await connection.close()

    asyncio.run(verify_history())
    asyncio.run(execute("UPDATE accounts SET status = 'BLOCKED' WHERE id = $1::uuid", landlord))
    assert client.get(inventory, headers=owner).status_code == 403
    assert client.post(visibility, headers=owner, json={"action": "hide"}).status_code == 403


def test_private_upload_reencodes_and_expires(accounts_client: tuple[str, TestClient]) -> None:
    from io import BytesIO

    from PIL import Image

    dsn, client = accounts_client

    def authenticate(registration: dict[str, str]) -> dict[str, str]:
        assert client.post("/v1/accounts", json=registration).status_code == 201
        token = client.post(
            "/v1/auth/token",
            json={"email": registration["email"], "password": registration["password"]},
        )
        assert token.status_code == 200
        return {"Authorization": f"Bearer {token.json()['access_token']}"}

    owner = authenticate(REGISTRATION)
    neighbor = authenticate(
        {**REGISTRATION, "email": "neighbor@example.net", "phone": "+70000000030"}
    )
    source = BytesIO()
    exif = Image.Exif()
    exif[0x010E] = "private synthetic demonstration text"
    Image.new("RGB", (2400, 1200), "blue").save(source, "JPEG", exif=exif)
    jpeg = source.getvalue()
    payload = {"content": jpeg, "headers": {"Content-Type": "image/jpeg", **owner}}
    response = client.post("/v1/uploads", **payload)
    assert response.status_code == 201
    verify_contract("/v1/uploads", "POST", response)
    metadata = response.json()
    assert (metadata["width"], metadata["height"]) == (1920, 960)
    location = response.headers["Location"]
    assert client.get(location).status_code == 401
    assert client.get(location, headers=neighbor).status_code == 404
    owner_record = client.get(location, headers=owner)
    assert owner_record.json() == metadata
    verify_contract("/v1/uploads/{id}", "GET", owner_record, identifier=metadata["id"])
    assert (
        client.post(
            "/v1/uploads", content=jpeg, headers={"Content-Type": "image/png", **owner}
        ).status_code
        == 415
    )
    assert (
        client.post("/v1/uploads", content=b"not an image", headers=payload["headers"]).status_code
        == 422
    )
    assert (
        client.post(
            "/v1/uploads", content=b"x" * (5 * 1024 * 1024 + 1), headers=payload["headers"]
        ).status_code
        == 413
    )

    async def verify_and_expire() -> None:
        connection = await asyncpg.connect(dsn)
        try:
            stored = await connection.fetchval(
                "SELECT normalized_jpeg FROM photo_uploads WHERE id = $1", metadata["id"]
            )
            with Image.open(BytesIO(stored)) as cleaned:
                assert cleaned.format == "JPEG"
                assert not cleaned.getexif()
            await connection.execute(
                """
                UPDATE photo_uploads SET created_at = now() - interval '25 hours',
                    expires_at = now() - interval '1 hour' WHERE id = $1
                """,
                metadata["id"],
            )
        finally:
            await connection.close()

    asyncio.run(verify_and_expire())
    assert client.get(location, headers=owner).status_code == 404
    assert client.post("/v1/uploads", **payload).status_code == 201


def test_listing_submissions_hide_until_moderated(
    accounts_client: tuple[str, TestClient],
) -> None:
    from io import BytesIO

    from PIL import Image

    dsn, client = accounts_client

    async def execute(sql: str, *args: object) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            await connection.execute(sql, *args)
        finally:
            await connection.close()

    def register(email: str) -> dict[str, str]:
        result = client.post("/v1/accounts", json={**REGISTRATION, "email": email})
        assert result.status_code == 201
        token = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert token.status_code == 200
        return {"Authorization": f"Bearer {token.json()['access_token']}"}

    owner = register("listing-owner@example.net")
    reviewer = register("listing-moderator@example.net")
    asyncio.run(
        execute(
            "UPDATE accounts SET is_moderator = true WHERE email = $1",
            "listing-moderator@example.net",
        )
    )
    image = BytesIO()
    Image.new("RGB", (20, 10), "green").save(image, "PNG")
    upload = client.post(
        "/v1/uploads", headers={"Content-Type": "image/png", **owner}, content=image.getvalue()
    )
    assert upload.status_code == 201
    photo = upload.json()["id"]
    amenity_id = str(uuid4())
    asyncio.run(
        execute("INSERT INTO amenities (id,code,name) VALUES ($1,'wifi','Wi-Fi')", amenity_id)
    )
    details = {
        "district": "Центральный",
        "rooms": 2,
        "description": "Синтетическое объявление",
        "rules": "Без шума ночью",
        "tariffs": [{"type": "daily", "rate": "2100.50"}],
        "availability": [{"start": "2032-01-10", "end": "2032-01-20"}],
        "photo_ids": [photo],
        "amenity_ids": [amenity_id],
    }
    address = {"city": "Омск", "street": "Тестовая", "building": "15", "apartment": "17342"}
    payload = details | {"address": address}
    initial = client.post("/v1/listings", headers=owner, json=payload)
    assert initial.status_code == 201, initial.text
    verify_contract("/v1/listings", "POST", initial)
    data = initial.json()
    assert data["version_number"] == 1
    assert data["moderation_status"] == "PENDING_REVIEW"
    path = f"/v1/listings/{data['listing_id']}"
    old_version = initial.headers["Location"]
    public_photo = f"{path}/photos/{photo}"
    assert client.get(old_version, headers=owner).json() == data
    editable = old_version + "?include_fields=true"
    fields = client.get(editable, headers=owner).json()["fields"]
    assert fields == {**details, "latitude": None, "longitude": None}
    assert client.get(editable, headers=reviewer).status_code == 404
    assert client.get(path + "/reviews").status_code == 404
    assert client.get(old_version, headers=reviewer).status_code == 404
    assert client.get(path).status_code == 404
    assert client.get(public_photo).status_code == 404
    inventory = f"/v1/accounts/me/listings?listing_id={data['listing_id']}"
    assert client.get(inventory, headers=owner).json()["items"][0]["cover_id"] == photo
    assert client.get(inventory, headers=reviewer).json()["items"] == []
    assert photo not in client.get("/v1/listings").text
    review_photo = f"{old_version}/photos/{photo}"
    assert client.get(review_photo).status_code == 401
    assert client.get(review_photo, headers=owner).headers["content-type"] == "image/jpeg"
    assert client.get(review_photo, headers=reviewer).status_code == 200
    unrelated = register("listing-neighbor@example.net")
    assert client.get(review_photo, headers=unrelated).status_code == 404
    duplicate = client.post(
        "/v1/listings",
        headers=owner,
        json=payload | {"address": address | {"street": "  тЕСтоВАя  "}},
    )
    assert duplicate.status_code == 409

    queue = "/v1/moderation/listing-versions"
    queued = client.get(queue, headers=reviewer).json()["items"]
    assert {item["id"]: item["possible_duplicate"] for item in queued} == {data["id"]: False}
    neighbor_photo = client.post(
        "/v1/uploads",
        headers={"Content-Type": "image/png", **unrelated},
        content=image.getvalue(),
    )
    assert neighbor_photo.status_code == 201
    neighbor = client.post(
        "/v1/listings",
        headers=unrelated,
        json=payload | {"photo_ids": [neighbor_photo.json()["id"]]},
    )
    assert neighbor.status_code == 201
    queued = client.get(queue, headers=reviewer).json()["items"]
    assert {item["id"]: item["possible_duplicate"] for item in queued} == {
        data["id"]: True,
        neighbor.json()["id"]: True,
    }

    other = client.post("/v1/listings", headers=reviewer, json=payload)
    assert other.status_code == 422
    invalid_period = details | {"availability": [{"start": "2032-01-15", "end": "2032-01-10"}]}
    assert client.post(f"{path}/versions", headers=owner, json=invalid_period).status_code == 422
    assert client.post(f"{path}/versions", headers=reviewer, json=details).status_code == 404
    asyncio.run(
        execute(
            "UPDATE accounts SET is_moderator = true WHERE email = $1", "listing-owner@example.net"
        )
    )
    assert data["id"] not in client.get(queue, headers=owner).text
    self_review = client.post(
        f"{old_version}/moderation-decisions", headers=owner, json={"outcome": "APPROVED"}
    )
    assert self_review.status_code == 403
    assert client.get(path).status_code == 404
    decision = client.post(
        f"{old_version}/moderation-decisions", headers=reviewer, json={"outcome": "APPROVED"}
    )
    assert decision.status_code == 201
    version = client.get(path)
    verify_contract("/v1/listings/{id}", "GET", version, identifier=data["listing_id"])
    assert version.json()["photo_ids"] == [photo]
    cards = client.get("/v1/listings")
    verify_contract("/v1/listings", "GET", cards)
    assert cards.json()["items"][0]["photo_ids"] == [photo]
    assert neighbor_photo.json()["id"] not in cards.text
    assert version.json()["amenity_codes"] == ["wifi"]
    assert "17342" not in version.text
    public = client.get(public_photo)
    assert public.headers["content-type"] == "image/jpeg"
    with Image.open(BytesIO(public.content)) as rendered:
        assert rendered.format == "JPEG"
        assert not rendered.getexif()

    changed = client.post(
        f"{path}/versions", headers=owner, json=details | {"description": "Новая версия"}
    )
    assert changed.status_code == 201, changed.text
    verify_contract("/v1/listings/{id}/versions", "POST", changed, identifier=data["listing_id"])
    assert changed.json()["version_number"] == 2
    assert client.get(path).status_code == 404
    assert client.get(public_photo).status_code == 404
    assert client.get(old_version, headers=owner).json()["moderation_status"] == "APPROVED"
    assert client.get(changed.headers["Location"], headers=owner).json() == changed.json()


def test_public_review_rating_is_computed_from_completed_bookings(
    accounts_client: tuple[str, TestClient],
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    dsn, client = accounts_client
    listing_id = "00000000-0000-4000-8000-000000000101"
    landlord_id = "00000000-0000-4000-8000-000000000002"

    async def execute(sql: str, *args: object) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            await connection.execute(sql, *args)
        finally:
            await connection.close()

    def login(email: str) -> dict[str, str]:
        result = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert result.status_code == 200
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    def register(email: str) -> tuple[str, dict[str, str]]:
        created = client.post("/v1/accounts", json={**REGISTRATION, "email": email})
        assert created.status_code == 201
        return created.json()["id"], login(email)

    asyncio.run(execute((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")))
    renter_email = "review-renter@example.net"
    renter_id, renter = register(renter_email)
    other_id, other = register("review-stranger@example.net")
    asyncio.run(
        execute(
            """
            UPDATE accounts SET email = 'review-landlord@example.net', password_hash = (
                SELECT password_hash FROM accounts WHERE email = $2
            ) WHERE id = $1
            """,
            landlord_id,
            renter_email,
        )
    )
    landlord = login("review-landlord@example.net")
    profile = f"/v1/accounts/{landlord_id}/reviews"
    assert client.get(profile).json() == {
        "items": [],
        "next_cursor": None,
        "average_rating": None,
        "review_count": 0,
    }
    assert client.get(f"/v1/accounts/{uuid4()}/reviews").status_code == 404

    def book(key: str, start: str, end: str) -> str:
        result = client.post(
            "/v1/bookings",
            headers={**renter, "Idempotency-Key": key},
            json={
                "listing_id": listing_id,
                "rental_type": "daily",
                "start_date": start,
                "end_date": end,
            },
        )
        assert result.status_code == 201
        return result.json()["id"]

    first_id = book("review-first", "2032-01-15", "2032-01-17")
    second_id = book("review-second", "2032-01-18", "2032-01-20")
    first = f"/v1/bookings/{first_id}/reviews"
    second = f"/v1/bookings/{second_id}/reviews"
    assert client.post(first, json={"rating": 5}).status_code == 401
    assert client.post(first, headers=renter, json={"rating": 5}).status_code == 409
    assert client.post(first, headers=other, json={"rating": 5}).status_code == 404
    for invalid in (
        {"rating": "5"},
        {"rating": True},
        {"rating": 0},
        {"rating": 6},
        {"rating": 5, "body": "   "},
        {"rating": 5, "recipient_id": other_id},
    ):
        assert client.post(first, headers=renter, json=invalid).status_code == 422

    # A disposable fixture reaches COMPLETED; the scheduled lifecycle is a separate slice.
    asyncio.run(
        execute(
            "UPDATE bookings SET status = 'COMPLETED' WHERE id = ANY($1::uuid[])",
            [first_id, second_id],
        )
    )

    def submit_review() -> Response:
        return client.post(first, headers=renter, json={"rating": 5, "body": "  Описание верное. "})

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = [work.result() for work in (pool.submit(submit_review), pool.submit(submit_review))]
    created, conflict = sorted((a, b), key=lambda response: response.status_code)
    assert created.status_code == 201
    verify_contract("/v1/bookings/{id}/reviews", "POST", created, identifier=first_id)
    assert conflict.status_code == 409
    assert conflict.json()["type"] == "/problems/review-exists"
    review = created.json()
    assert set(review) == {"id", "rating", "body", "created_at"}
    assert review["body"] == "Описание верное."
    assert created.headers["Location"] == f"{profile}/{review['id']}"
    assert client.get(created.headers["Location"]).json() == review
    assert client.get(f"/v1/accounts/{other_id}/reviews/{review['id']}").status_code == 404

    reciprocal = client.post(first, headers=landlord, json={"rating": 4})
    assert reciprocal.status_code == 201
    assert reciprocal.headers["Location"].startswith(f"/v1/accounts/{renter_id}/reviews/")
    assert reciprocal.json()["body"] is None
    assert client.get(f"/v1/accounts/{renter_id}/reviews").json()["average_rating"] == 4

    asyncio.run(execute("UPDATE accounts SET status = 'BLOCKED' WHERE id = $1", renter_id))
    assert client.post(second, headers=renter, json={"rating": 3}).status_code == 403
    asyncio.run(execute("UPDATE accounts SET status = 'ACTIVE' WHERE id = $1", renter_id))
    next_review = client.post(second, headers=renter, json={"rating": 2})
    assert next_review.status_code == 201
    page = client.get(profile, params={"limit": 1})
    verify_contract("/v1/accounts/{id}/reviews", "GET", page, identifier=landlord_id)
    assert page.json()["items"] == [next_review.json()]
    assert page.json()["average_rating"] == 3.5
    assert page.json()["review_count"] == 2
    cursor = page.json()["next_cursor"]
    continued = client.get(profile, params={"limit": 1, "cursor": cursor}).json()
    assert continued["items"] == [review]
    assert continued["average_rating"] == 3.5
    assert continued["next_cursor"] is None
    assert (
        client.get(f"/v1/accounts/{other_id}/reviews", params={"cursor": cursor}).status_code == 422
    )


@pytest.mark.parametrize("configured", [True, False], ids=["valkey", "valkey-unreachable"])
def test_catalog_cache_does_not_decide_public_visibility_or_dates(
    accounts_client: tuple[str, TestClient], configured: bool
) -> None:
    from time import monotonic, sleep
    from urllib.parse import urlsplit
    from uuid import UUID

    from redis import Redis

    from rental_app.catalog.event_delivery import (
        CacheDelivery,
        ListingEventV1,
        handle_cache_delivery,
    )
    from rental_app.catalog.valkey import ValkeyTariffCache

    dsn, _ = accounts_client
    listing = UUID("00000000-0000-4000-8000-000000000101")
    first = UUID("00000000-0000-4000-8000-000000000301")
    next_version = uuid4()
    key = f"rental:public-tariffs:v1:{listing}:{first}"
    status = os.getenv("VALKEY_TEST_URL")
    if configured and not status:
        pytest.skip("Set VALKEY_TEST_URL to a disposable local Valkey database 15")
    target = urlsplit(status or "redis://127.0.0.1:1/15")
    assert target.hostname in {"127.0.0.1", "localhost"} and target.path == "/15"
    url = status if configured else "redis://127.0.0.1:1/15"

    async def execute(statement: str, *args: object) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            await connection.execute(statement, *args)
        finally:
            await connection.close()

    async def deliver_invalidation() -> CacheDelivery:
        event = ListingEventV1(
            schema_version=1,
            event_id=uuid4(),
            event_type="ListingHidden",
            occurred_at=datetime.now(UTC),
            listing_id=listing,
            affected_version_ids=(first,),
        )
        assert url is not None
        adapter = ValkeyTariffCache(url, 5)
        try:
            return await handle_cache_delivery(
                adapter, event.model_dump_json().encode(), str(event.event_id)
            )
        finally:
            await adapter.close()

    asyncio.run(execute((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")))
    start = datetime.now(UTC).date() + timedelta(days=14)
    end = start + timedelta(days=2)
    dates = {"start_date": start.isoformat(), "end_date": end.isoformat()}
    query = {**dates, "limit": 1}
    app = create_app(
        Settings(database_url=dsn, jwt_signing_secret=SIGNING_SECRET, catalog_valkey_url=url)
    )
    with TestClient(app, base_url=ORIGIN) as client:
        read = client.get("/v1/listings", params=query)
        assert read.status_code == 200, read.text
        verify_contract("/v1/listings", "GET", read)
        original = read.json()["items"][0]
        assert original["id"] == str(listing)
        assert original["tariffs"] == [
            {"type": "daily", "rate": "2500.50", "currency": "RUB"},
            {"type": "monthly", "rate": "30000.00", "currency": "RUB"},
        ]
        assert (
            client.get(
                "/v1/listings", params={"rental_type": "daily", "max_rate": "2500.49"}
            ).json()["items"]
            == []
        )
        assert "private_address" not in original and "apt" not in original["address"]

        if not configured:
            assert client.get("/v1/listings", params=query).json() == read.json()
            assert asyncio.run(deliver_invalidation()) is CacheDelivery.RETRY
            return

        assert url is not None
        with Redis.from_url(url, decode_responses=True) as valkey:
            payload = valkey.get(key)
            assert payload is not None and "address" not in payload and "2500.50" in payload
            assert 0 < valkey.pttl(key) <= 5000
            before = valkey.info("stats")["keyspace_hits"]
            assert client.get("/v1/listings", params=query).json() == read.json()
            assert valkey.info("stats")["keyspace_hits"] > before

            for corrupt_value in (b'[{"private_address":"not public"}]', b"\xff"):
                valkey.set(key, corrupt_value, ex=5)
                recovered = client.get("/v1/listings", params=query)
                assert recovered.status_code == 200, recovered.text
                assert recovered.json() == read.json()
                assert valkey.get(key) == payload
            assert valkey.pexpire(key, 1)
            deadline = monotonic() + 1
            while valkey.exists(key) and monotonic() < deadline:
                sleep(0.005)
            assert not valkey.exists(key)
            assert client.get("/v1/listings", params=query).json() == read.json()
            assert valkey.exists(key)

            assert asyncio.run(deliver_invalidation()) is CacheDelivery.APPLIED
            assert not valkey.exists(key)
            assert client.get("/v1/listings", params=query).json() == read.json()
            assert valkey.exists(key)

            # The stale cache exists, but an account/moderation hide takes effect in PostgreSQL.
            asyncio.run(execute("UPDATE listings SET account_hidden = true WHERE id = $1", listing))
            assert client.get("/v1/listings", params=query).json()["items"] == []
            assert valkey.exists(key)
            asyncio.run(
                execute("UPDATE listings SET account_hidden = false WHERE id = $1", listing)
            )

            # A real booking writes a PostgreSQL block; it must affect the very next query.
            assert client.post("/v1/accounts", json=REGISTRATION).status_code == 201
            token = client.post(
                "/v1/auth/token",
                json={"email": REGISTRATION["email"], "password": REGISTRATION["password"]},
            ).json()["access_token"]
            booking = client.post(
                "/v1/bookings",
                headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "cached-calendar"},
                json={"listing_id": str(listing), "rental_type": "daily", **dates},
            )
            assert booking.status_code == 201, booking.text
            assert client.get("/v1/listings", params=query).json()["items"] == []

            # Independently revised, approved data must use the new key even if the old key exists.
            asyncio.run(
                execute(
                    """
                    INSERT INTO listing_versions (
                        id, listing_id, version_number, moderation_status, public_address,
                        private_address, district, rooms, description, rules
                    ) SELECT $1, listing_id, 2, 'APPROVED', public_address,
                             private_address, district, rooms, description, rules
                      FROM listing_versions WHERE id = $2
                    """,
                    next_version,
                    first,
                )
            )
            asyncio.run(
                execute(
                    """
                    INSERT INTO rental_tariffs (id, listing_version_id, rental_type, rate, currency)
                    VALUES (gen_random_uuid(), $1, 'daily', 3333.00, 'RUB')
                    """,
                    next_version,
                )
            )
            visible = client.get("/v1/listings").json()["items"]
            assert visible[0]["tariffs"] == [
                {"type": "daily", "rate": "3333.00", "currency": "RUB"}
            ]
            assert valkey.exists(f"rental:public-tariffs:v1:{listing}:{next_version}")


@pytest.mark.e2e
def test_catalog_hide_retries_through_real_rabbit_and_valkey(
    accounts_client: tuple[str, TestClient],
) -> None:
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager, suppress
    from urllib.parse import urlsplit
    from uuid import UUID

    import aio_pika
    from redis.asyncio import Redis

    from rental_app.catalog.broker import consume_one, declare, relay_one, retry_queue, run_catalog
    from rental_app.catalog.valkey import ValkeyTariffCache

    rabbit, valkey = os.getenv("CATALOG_RABBIT_TEST_URL"), os.getenv("VALKEY_TEST_URL")
    if not rabbit or not valkey:
        pytest.skip("Set isolated CATALOG_RABBIT_TEST_URL and VALKEY_TEST_URL")
    for address, target in ((rabbit, "/catalog-test"), (valkey, "/15")):
        parsed = urlsplit(address)
        assert parsed.hostname in {"127.0.0.1", "localhost"} and parsed.path == target
    dsn, _ = accounts_client
    listing = UUID("00000000-0000-4000-8000-000000000101")
    version = UUID("00000000-0000-4000-8000-000000000301")
    key = f"rental:public-tariffs:v1:{listing}:{version}"

    @asynccontextmanager
    async def connections() -> AsyncIterator[asyncpg.Connection]:
        connection = await asyncpg.connect(dsn)
        try:
            yield connection
        finally:
            await connection.close()

    async def run(api: TestClient) -> None:
        async with connections() as db:
            for fixture in ("seed-lr04-demo.sql", "seed-lr04-v1-catalog.sql"):
                await db.execute((ROOT / "scripts" / fixture).read_text(encoding="utf-8"))
            assert api.post("/v1/accounts", json=REGISTRATION).status_code == 201
            await db.execute(
                """
                UPDATE accounts SET email = 'landlord@example.net',
                    password_hash = (SELECT password_hash FROM accounts WHERE email = $1)
                WHERE id = '00000000-0000-4000-8000-000000000002'
                """,
                REGISTRATION["email"],
            )
        owner = api.post(
            "/v1/auth/token",
            json={"email": "landlord@example.net", "password": REGISTRATION["password"]},
        )
        assert owner.status_code == 200
        cache = ValkeyTariffCache(valkey, 60)
        try:
            async with Redis.from_url(valkey) as redis, await aio_pika.connect(rabbit) as broker:
                channel = await broker.channel(publisher_confirms=True, on_return_raises=True)
                exchange, queue = await declare(channel)
                await redis.delete(key)
                first = api.get("/v1/listings")
                assert first.status_code == 200 and first.json()["items"]
                assert await redis.pttl(key) > 40_000
                warm_payload = await redis.get(key)
                assert isinstance(warm_payload, bytes)
                # A real Valkey pause outlasts the 50-ms client deadline without evicting the key.
                await redis.client_pause(300, all=True)
                fallback = api.get("/v1/listings")
                assert fallback.status_code == 200 and fallback.json() == first.json()

                hidden = api.post(
                    f"/v1/listings/{listing}/visibility",
                    headers={"Authorization": f"Bearer {owner.json()['access_token']}"},
                    json={"action": "hide", "reason": "Ремонт"},
                )
                assert hidden.status_code == 200 and hidden.json()["visibility"] == "HIDDEN"
                assert api.get(f"/v1/listings/{listing}").status_code == 404
                assert await redis.exists(key)
                assert await relay_one(connections, exchange)
                async with connections() as db:
                    assert (
                        await db.fetchval(
                            """
                        SELECT count(*) FROM catalog_cache_outbox
                        WHERE listing_id=$1 AND event_type='ListingHidden'
                          AND published_at IS NOT NULL
                        """,
                            listing,
                        )
                        == 1
                    )

                await redis.client_pause(300, all=True)
                assert await consume_one(queue, channel.default_exchange, cache)
                delay_queue = await channel.get_queue(retry_queue(1), ensure=True)
                assert delay_queue.declaration_result.message_count == 1
                assert await redis.exists(key)

                async with asyncio.timeout(10):
                    while not await consume_one(queue, channel.default_exchange, cache):
                        await asyncio.sleep(0.1)
                assert not await redis.exists(key)

                # Drive the actual polling task for a second, independent event.
                await redis.set(key, warm_payload, ex=60)
                restored = api.post(
                    f"/v1/listings/{listing}/visibility",
                    headers={"Authorization": f"Bearer {owner.json()['access_token']}"},
                    json={"action": "restore"},
                )
                assert restored.status_code == 200 and restored.json()["visibility"] == "PUBLISHED"
                worker = asyncio.create_task(run_catalog(connections, rabbit, cache))
                try:
                    async with asyncio.timeout(10):
                        while await redis.exists(key):
                            await asyncio.sleep(0.1)
                finally:
                    worker.cancel()
                    with suppress(asyncio.CancelledError):
                        await worker
        finally:
            await cache.close()

    settings = Settings(
        database_url=dsn,
        jwt_signing_secret=SIGNING_SECRET,
        catalog_valkey_url=valkey,
        catalog_cache_ttl_seconds=60,
    )
    with TestClient(create_app(settings), base_url=ORIGIN) as api:
        asyncio.run(run(api))
