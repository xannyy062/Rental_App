"""Defensive response invariants independent from middleware constants."""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from rental_app.api.problems import ApiProblemError
from rental_app.app import create_app
from rental_app.config import Settings


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        pytest.param("/v1/example", 200, id="ordinary-response"),
        pytest.param("/v1/rejected", 403, id="handled-problem"),
        pytest.param("/v1/unknown-path", 404, id="routing-problem"),
    ],
)
def test_versioned_responses_apply_security_headers(path: str, expected: int) -> None:
    app = create_app(Settings(database_url="postgresql://demo:demo@127.0.0.1:1/rental_app"))

    @app.get("/v1/example")
    async def example() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/v1/rejected")
    async def rejected() -> None:
        raise ApiProblemError("forbidden")

    with TestClient(app) as client:
        response = client.get(path)
    assert response.status_code == expected
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    if expected == 403:
        assert response.headers["Content-Type"] == "application/problem+json"
        assert UUID(response.json()["request_id"]) == UUID(response.headers["X-Request-Id"])
