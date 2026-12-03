import subprocess
import sys
from pathlib import Path
from typing import Annotated
from unittest.mock import patch

import httpx
import pytest
from fastapi import Depends, FastAPI

from rental_app.__main__ import main
from rental_app.app import create_app
from rental_app.config import Settings, get_settings

DATABASE_URL = "postgresql://demo:demo@localhost:5432/rental_app"


@pytest.mark.asyncio
async def test_create_app_uses_explicit_version_and_serves_documentation() -> None:
    settings = Settings(database_url=DATABASE_URL, app_version="1.2.3")
    transport = httpx.ASGITransport(app=create_app(settings))

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        docs = await client.get("/docs")
        schema = await client.get("/openapi.json")

    assert docs.status_code == 200
    assert schema.status_code == 200
    assert schema.json()["info"] == {"title": "Rental App API", "version": "1.2.3"}


@pytest.mark.asyncio
async def test_each_app_resolves_its_own_settings_through_depends() -> None:
    first = create_app(Settings(database_url=DATABASE_URL, environment="test", port=8081))
    second = create_app(Settings(database_url=DATABASE_URL, environment="production", port=8082))

    def read_settings(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, int | str]:
        return {"environment": settings.environment, "port": settings.port}

    first.add_api_route("/test-config", read_settings)
    second.add_api_route("/test-config", read_settings)

    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=first), base_url="http://test"
        ) as client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=second), base_url="http://test"
        ) as second_client,
    ):
        first_response = await client.get("/test-config")
        second_response = await second_client.get("/test-config")

    assert first_response.json() == {"environment": "test", "port": 8081}
    assert second_response.json() == {"environment": "production", "port": 8082}


def test_factory_loads_settings_when_no_configuration_is_passed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("APP_VERSION", "2.0.0")

    app = create_app()

    assert app.version == "2.0.0"


def test_import_does_not_create_application() -> None:
    script = (
        "import fastapi; from unittest.mock import patch\n"
        "with patch.object(fastapi.FastAPI, '__init__', side_effect=AssertionError):\n"
        "    import rental_app.app\n"
        "    import rental_app.__main__\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=15, check=False
    )

    assert result.returncode == 0, result.stderr


def test_main_starts_uvicorn_with_validated_configuration(
    monkeypatch: pytest.MonkeyPatch, isolated_logging: None
) -> None:
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("PORT", "8175")
    monkeypatch.setenv("LOG_LEVEL", "warning")
    monkeypatch.setenv("APP_VERSION", "1.2.3")

    with patch("rental_app.__main__.uvicorn.run") as run:
        exit_code = main()

    assert exit_code == 0
    run.assert_called_once()
    (app,) = run.call_args.args
    assert isinstance(app, FastAPI)
    assert app.version == "1.2.3"
    assert run.call_args.kwargs == {
        "host": "0.0.0.0",
        "port": 8175,
        "log_level": "warning",
        "log_config": None,
        "access_log": False,
    }


@pytest.mark.parametrize(
    ("dotenv", "expected"),
    [
        pytest.param("", "DATABASE_URL: required setting", id="missing-dsn"),
        pytest.param(
            "DATABASE_URL=https://demo:private-password@localhost/db\n",
            "DATABASE_URL: expected a PostgreSQL DSN",
            id="invalid-dsn",
        ),
        pytest.param(
            f"DATABASE_URL={DATABASE_URL}\nEXTRA_TOKEN=private-password\n",
            ".env: unknown setting",
            id="unknown-env-file-key",
        ),
    ],
)
def test_module_exits_with_safe_configuration_error(dotenv: str, expected: str) -> None:
    Path(".env").write_text(dotenv, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "rental_app"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 1
    assert "configuration_invalid" in result.stderr
    assert expected in result.stderr
    output = result.stdout + result.stderr
    assert "private-password" not in output
    assert "://demo:" not in output
    assert "Traceback" not in output
