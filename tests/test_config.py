from pathlib import Path

import pytest
from pydantic import ValidationError

from rental_app.config import get_settings

DATABASE_URL = "postgresql://demo:demo@localhost:5432/rental_app"


@pytest.fixture
def configured_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)


def test_settings_load_defaults_and_required_dsn_from_env_file() -> None:
    Path(".env").write_text(f"database_url={DATABASE_URL}\n", encoding="utf-8")

    settings = get_settings()

    assert str(settings.database_url) == DATABASE_URL
    assert settings.port == 8080
    assert settings.log_level == "info"
    assert settings.environment == "development"
    assert settings.booking_store == "memory"
    assert settings.app_version == "0.0.0-dev"


def test_settings_require_database_url() -> None:
    with pytest.raises(ValidationError) as error:
        get_settings()

    assert [(issue["loc"], issue["type"]) for issue in error.value.errors()] == [
        (("database_url",), "missing"),
    ]


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        pytest.param("port", "1", 1, id="lowest-port"),
        pytest.param("port", "8443", 8443, id="custom-port"),
        pytest.param("port", "65535", 65535, id="highest-port"),
        pytest.param("log_level", "debug", "debug", id="debug-level"),
        pytest.param("log_level", "info", "info", id="info-level"),
        pytest.param("log_level", "warning", "warning", id="warning-level"),
        pytest.param("log_level", "error", "error", id="error-level"),
        pytest.param("environment", "development", "development", id="development"),
        pytest.param("environment", "test", "test", id="test"),
        pytest.param("environment", "production", "production", id="production"),
        pytest.param("booking_store", "postgres", "postgres", id="postgres-booking-store"),
        pytest.param("app_version", "1.2.3", "1.2.3", id="custom-version"),
    ],
)
def test_settings_accept_supported_environment_values(
    configured_environment: None,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
    expected: int | str,
) -> None:
    monkeypatch.setenv(name.upper(), value)

    settings = get_settings()

    assert getattr(settings, name) == expected


@pytest.mark.parametrize(
    ("name", "value", "error_type"),
    [
        pytest.param("database_url", "https://db.example", "url_scheme", id="non-postgres-dsn"),
        pytest.param("database_url", "broken-dsn", "url_parsing", id="malformed-dsn"),
        pytest.param("port", "0", "greater_than_equal", id="below-port-range"),
        pytest.param("port", "65536", "less_than_equal", id="above-port-range"),
        pytest.param("port", "abc", "int_parsing", id="nonnumeric-port"),
        pytest.param("log_level", "trace", "literal_error", id="unknown-log-level"),
        pytest.param("environment", "staging", "literal_error", id="unknown-environment"),
        pytest.param("booking_store", "redis", "literal_error", id="unknown-booking-store"),
    ],
)
def test_settings_reject_invalid_environment_values(
    configured_environment: None,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
    error_type: str,
) -> None:
    monkeypatch.setenv(name.upper(), value)

    with pytest.raises(ValidationError) as error:
        get_settings()

    assert [(issue["loc"], issue["type"]) for issue in error.value.errors()] == [
        ((name,), error_type),
    ]


def test_settings_reject_unknown_env_file_keys() -> None:
    Path(".env").write_text(f"DATABASE_URL={DATABASE_URL}\nUNEXPECTED=yes\n", encoding="utf-8")

    with pytest.raises(ValidationError) as error:
        get_settings()

    assert [(issue["loc"], issue["type"]) for issue in error.value.errors()] == [
        (("unexpected",), "extra_forbidden"),
    ]


def test_environment_values_override_env_file_values(monkeypatch: pytest.MonkeyPatch) -> None:
    Path(".env").write_text("DATABASE_URL=invalid\nPORT=8080\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("PORT", "9090")

    settings = get_settings()

    assert str(settings.database_url) == DATABASE_URL
    assert settings.port == 9090


def test_get_settings_reuses_the_validated_configuration(
    configured_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = get_settings()
    monkeypatch.setenv("PORT", "9090")

    cached = get_settings()

    assert cached is original
    assert cached.port == 8080
