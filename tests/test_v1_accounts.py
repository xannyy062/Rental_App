"""HTTP account/session checks against a disposable migrated PostgreSQL."""

import asyncio
import os
from collections.abc import Iterator
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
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
    assert response.headers["Location"] == "/v1/accounts/me"
    assert response.json()["is_moderator"] is False
    assert "password" not in response.json()
    assert client.post("/v1/accounts", json=REGISTRATION).status_code == 409

    unauthorized = client.get("/v1/accounts/me", headers={"X-Request-Id": "test-no-token"})
    assert unauthorized.status_code == 401
    assert unauthorized.json()["request_id"] == unauthorized.headers["X-Request-Id"]
    assert unauthorized.headers["WWW-Authenticate"] == "Bearer"
    assert unauthorized.headers["X-Content-Type-Options"] == "nosniff"
    assert client.get("/docs").status_code == 404

    auth = client.post(
        "/v1/auth/token",
        json={"email": REGISTRATION["email"], "password": REGISTRATION["password"]},
    )
    assert auth.status_code == 200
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
