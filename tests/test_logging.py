import json
import logging
from datetime import datetime, timedelta
from typing import Literal

import pytest
import structlog
from fastapi.testclient import TestClient

from rental_app.app import create_app
from rental_app.config import Settings
from rental_app.logging import configure_logging


@pytest.mark.parametrize("environment", ["test", "production"])
def test_json_logging_includes_startup_event_once(
    logging_settings: Settings,
    capsys: pytest.CaptureFixture[str],
    environment: Literal["test", "production"],
) -> None:
    settings = logging_settings.model_copy(update={"environment": environment})
    configure_logging(settings)
    app = create_app(settings)
    assert capsys.readouterr().out == ""

    with TestClient(app) as client:
        client.get("/health")
        client.get("/version")

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [record["event"] for record in records] == [
        "service_started",
        "request_handled",
        "request_handled",
    ]
    assert records[0] | {"timestamp": None} == {
        "event": "service_started",
        "level": "info",
        "timestamp": None,
        "version": settings.app_version,
        "environment": environment,
        "port": settings.port,
    }
    assert all(
        datetime.fromisoformat(record["timestamp"]).utcoffset() == timedelta(0)
        for record in records
    )


def test_reconfiguration_updates_log_levels_and_does_not_duplicate_uvicorn_records(
    logging_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    logger = structlog.get_logger()
    uvicorn_logger = logging.getLogger("uvicorn.error")
    logger.info("before_reconfiguration")
    settings = logging_settings.model_copy(update={"log_level": "warning"})
    configure_logging(settings)
    configure_logging(settings)

    logger.info("filtered_application_info")
    uvicorn_logger.info("filtered server info")
    logger.warning("application_warning")
    try:
        raise ValueError("synthetic-exception-secret")
    except ValueError:
        uvicorn_logger.exception("Exception in ASGI application\n")

    output = capsys.readouterr()
    records = [json.loads(line) for line in output.out.splitlines()]
    assert [(record["event"], record["level"]) for record in records] == [
        ("before_reconfiguration", "info"),
        ("application_warning", "warning"),
        ("uvicorn_asgi_error", "error"),
    ]
    assert records[-1]["error_type"] == "ValueError"
    assert "synthetic-exception-secret" not in output.out + output.err
    assert "Traceback" not in output.out + output.err


def test_development_logging_renders_readable_text(
    logging_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(logging_settings.model_copy(update={"environment": "development"}))

    structlog.get_logger().info("sample_event", version="1.2.3")

    output = capsys.readouterr().out
    assert "[info" in output
    assert "sample_event" in output
    assert "version=1.2.3" in output
