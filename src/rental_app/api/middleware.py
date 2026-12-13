import re
from time import perf_counter
from uuid import uuid4

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from structlog.contextvars import bind_contextvars, clear_contextvars

from rental_app.api.problems import SECURITY_HEADERS
from rental_app.logging import mark_request_failure_logged

REQUEST_ID_HEADER = "X-Request-Id"
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")
HTTP_METHODS = frozenset(
    {"GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS", "TRACE", "PATCH"}
)

logger = structlog.get_logger()


def route_template(scope: Scope) -> str:
    route = scope.get("route")
    return route.path if isinstance(route, Route) else "<unmatched>"


async def internal_server_error(request: Request, _error: Exception) -> PlainTextResponse:
    """Include the request ID on a 500 sent by the outer ServerErrorMiddleware."""
    return PlainTextResponse(
        "Internal Server Error",
        status_code=500,
        headers={REQUEST_ID_HEADER: request.state.request_id},
    )


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = perf_counter()
        values = Headers(scope=scope).getlist(REQUEST_ID_HEADER)
        request_id = (
            values[0]
            if len(values) == 1 and REQUEST_ID_PATTERN.fullmatch(values[0])
            else str(uuid4())
        )
        scope.setdefault("state", {})["request_id"] = request_id
        method = scope["method"]
        status_code = 500
        clear_contextvars()
        bind_contextvars(
            request_id=request_id,
            method=method if method in HTTP_METHODS else "OTHER",
        )

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                if scope["path"].startswith("/v1/"):
                    for key, value in SECURITY_HEADERS.items():
                        headers[key] = value
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception as error:
            logger.error(
                "request_failed",
                path=route_template(scope),
                status_code=status_code,
                duration_ms=(perf_counter() - start) * 1000,
                error_type=type(error).__name__,
            )
            mark_request_failure_logged(error)
            raise
        else:
            log = logger.error if status_code >= 500 else logger.info
            log(
                "request_handled",
                path=route_template(scope),
                status_code=status_code,
                duration_ms=(perf_counter() - start) * 1000,
            )
        finally:
            clear_contextvars()
