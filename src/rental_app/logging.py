import logging
import sys

import structlog
from structlog.typing import Processor

from rental_app.config import Settings

logger = structlog.get_logger()

_REQUEST_FAILURE_LOGGED = "_rental_app_request_failure_logged"

UVICORN_EVENTS = {
    "Started server process [%d]": "uvicorn_process_started",
    "Finished server process [%d]": "uvicorn_process_stopped",
    "Waiting for application startup.": "uvicorn_startup_pending",
    "Application startup complete.": "uvicorn_startup_complete",
    "Application startup failed. Exiting.": "uvicorn_startup_failed",
    "Shutting down": "uvicorn_shutting_down",
    "Waiting for application shutdown.": "uvicorn_shutdown_pending",
    "Application shutdown complete.": "uvicorn_shutdown_complete",
    "Application shutdown failed. Exiting.": "uvicorn_shutdown_failed",
    "Exception in ASGI application\n": "uvicorn_asgi_error",
    "Invalid HTTP request received.": "uvicorn_invalid_http_request",
}


def mark_request_failure_logged(error: Exception) -> None:
    """Mark the exception instance that middleware is about to re-raise."""
    vars(error)[_REQUEST_FAILURE_LOGGED] = True


class UvicornLogHandler(logging.Handler):
    """Forward server diagnostics using fixed events and safe fields."""

    def emit(self, record: logging.LogRecord) -> None:
        message = record.msg
        event = "uvicorn_diagnostic"
        if isinstance(message, str):
            event = UVICORN_EVENTS.get(message, event)
            if message.startswith("Uvicorn running on "):
                event = "uvicorn_listening"

        error = record.exc_info[1] if record.exc_info else message
        fields: dict[str, str | int] = {}
        if isinstance(error, BaseException):
            # Uvicorn receives the same exception after the request context is cleared.
            if event == "uvicorn_asgi_error" and vars(error).pop(_REQUEST_FAILURE_LOGGED, False):
                return
            fields["error_type"] = type(error).__name__
        if isinstance(error, OSError) and isinstance(error.errno, int):
            fields["errno"] = error.errno
        logger.log(record.levelno, event, **fields)


def configure_logging(settings: Settings) -> None:
    """Configure process-wide application and Uvicorn logging to stdout."""
    level = logging.getLevelNamesMapping()[settings.log_level.upper()]
    renderer: Processor = structlog.processors.JSONRenderer()
    if settings.environment == "development":
        renderer = structlog.dev.ConsoleRenderer(colors=False)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=False,
    )

    handler = UvicornLogHandler()
    for name in ("uvicorn", "uvicorn.error"):
        server_logger = logging.getLogger(name)
        server_logger.handlers = [handler]
        server_logger.setLevel(level)
        server_logger.propagate = False
