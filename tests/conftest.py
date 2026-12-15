import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
import structlog
from structlog.contextvars import bound_contextvars, clear_contextvars, get_contextvars

from rental_app.config import Settings, get_settings
from rental_app.logging import configure_logging


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    fields = {name.casefold() for name in Settings.model_fields}
    for name in os.environ:
        if name.casefold() in fields:
            monkeypatch.delenv(name)

    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


@pytest.fixture
def isolated_logging() -> Iterator[None]:
    configured = structlog.is_configured()
    config = structlog.get_config()
    loggers = [logging.getLogger(name) for name in ("uvicorn", "uvicorn.error")]
    logger_state = [(logger.handlers, logger.level, logger.propagate) for logger in loggers]
    with bound_contextvars(**get_contextvars()):
        clear_contextvars()
        try:
            yield
        finally:
            clear_contextvars()
            for logger, (handlers, level, propagate) in zip(loggers, logger_state, strict=True):
                logger.handlers = handlers
                logger.setLevel(level)
                logger.propagate = propagate
            structlog.reset_defaults()
            if configured:
                structlog.configure(**config)


@pytest.fixture
def logging_settings(isolated_logging: None) -> Settings:
    settings = Settings(
        database_url="postgresql://test:test@localhost:5432/test", environment="test"
    )
    configure_logging(settings)
    return settings


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        name = item.path.stem
        if name in {"test_postgres_booking_app", "test_v1_signatures", "test_m12_compose"}:
            item.add_marker(pytest.mark.e2e)
        elif name.startswith(("test_v1_", "test_postgres_")) or name == "test_migrations":
            item.add_marker(pytest.mark.integration)
        else:
            item.add_marker(pytest.mark.fast)
