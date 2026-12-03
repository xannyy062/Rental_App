import pytest
from fastapi.testclient import TestClient

from rental_app.app import create_app
from rental_app.config import Settings

DATABASE_URL = "postgresql://demo:demo@localhost:5432/rental_app"


@pytest.mark.parametrize(
    "database_url",
    [
        pytest.param(DATABASE_URL, id="default-dsn"),
        pytest.param("postgresql://demo:demo@127.0.0.1:1/rental_app", id="unavailable-database"),
    ],
)
def test_health_returns_ok_regardless_of_database_address(database_url: str) -> None:
    settings = Settings(database_url=database_url)

    with TestClient(create_app(settings)) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_version_returns_only_public_settings_for_each_app() -> None:
    first = Settings(database_url=DATABASE_URL, app_version="1.2.3", environment="test")
    second = Settings(database_url=DATABASE_URL, app_version="4.5.6", environment="production")

    with (
        TestClient(create_app(first)) as first_client,
        TestClient(create_app(second)) as second_client,
    ):
        first_response = first_client.get("/version")
        second_response = second_client.get("/version")

    assert first_response.status_code == 200
    assert first_response.json() == {"version": "1.2.3", "environment": "test"}
    assert second_response.status_code == 200
    assert second_response.json() == {"version": "4.5.6", "environment": "production"}


def test_openapi_documents_system_routes_and_response_models() -> None:
    settings = Settings(database_url=DATABASE_URL)

    with TestClient(create_app(settings)) as client:
        response = client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    for path, model in (("/health", "HealthResponse"), ("/version", "VersionResponse")):
        operation = paths[path]["get"]
        assert operation["tags"] == ["system"]
        schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema["$ref"] == f"#/components/schemas/{model}"
