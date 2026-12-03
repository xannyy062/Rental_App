import asyncio
import json
import logging
from uuid import UUID

import httpx
import pytest
import structlog
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from starlette.background import BackgroundTask
from starlette.responses import Response
from structlog.contextvars import bind_contextvars, get_contextvars

from rental_app.app import create_app
from rental_app.config import Settings


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        pytest.param([], None, id="absent"),
        pytest.param([("X-Request-Id", "")], None, id="empty"),
        pytest.param([("X-Request-Id", "a" * 64)], "a" * 64, id="max-length"),
        pytest.param([("X-Request-Id", "a" * 65)], None, id="too-long"),
        pytest.param([("X-Request-Id", "a+b")], None, id="invalid-character"),
        pytest.param([(b"x-request-id", b"caf\xe9")], None, id="non-ascii"),
        pytest.param([("X-Request-Id", " first")], None, id="leading-space"),
        pytest.param([("X-Request-Id", "ABC.def-0_1")], "ABC.def-0_1", id="valid"),
        pytest.param([("X-Request-Id", "first"), ("x-request-id", "second")], None, id="duplicate"),
    ],
)
def test_request_id_matches_response_state_and_log(
    logging_settings: Settings,
    capsys: pytest.CaptureFixture[str],
    headers: list[tuple[str, str]] | list[tuple[bytes, bytes]],
    expected: str | None,
) -> None:
    app = create_app(logging_settings)

    @app.get("/echo")
    async def echo(request: Request) -> dict[str, str]:
        return {"request_id": request.state.request_id}

    response = TestClient(app).get("/echo", headers=headers)

    request_id = response.headers["X-Request-Id"]
    assert response.status_code == 200
    if expected is None:
        assert UUID(request_id).version == 4
    else:
        assert request_id == expected
    assert response.json() == {"request_id": request_id}
    record = json.loads(capsys.readouterr().out)
    assert record["request_id"] == request_id
    assert record["event"] == "request_handled"
    assert record["method"] == "GET"
    assert record["path"] == "/echo"
    assert record["status_code"] == 200
    assert record["duration_ms"] >= 0


def test_logs_handled_responses_using_safe_paths_and_actual_statuses(
    logging_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    app = create_app(logging_settings)

    @app.get("/items/{item_id}")
    async def unavailable(item_id: str) -> None:
        raise HTTPException(503)

    client = TestClient(app)
    headers = {"Authorization": "Bearer synthetic-jwt", "Cookie": "session=synthetic-cookie"}
    missing = client.get("/unknown-synthetic-address?otp=synthetic-otp", headers=headers)
    wrong_method = client.post("/health", content="synthetic-body")
    unavailable_response = client.get("/items/synthetic-private-item")

    output = capsys.readouterr().out
    records = [json.loads(line) for line in output.splitlines()]
    for response, record, status, path, level in zip(
        (missing, wrong_method, unavailable_response),
        records,
        (404, 405, 503),
        ("<unmatched>", "/health", "/items/{item_id}"),
        ("info", "info", "error"),
        strict=True,
    ):
        assert response.status_code == record["status_code"] == status
        assert response.headers["X-Request-Id"] == record["request_id"]
        assert record["path"] == path
        assert record["level"] == level
        assert record["event"] == "request_handled"
    assert "synthetic-" not in output


@pytest.mark.parametrize("after_response_start", [False, True], ids=["before-start", "after-start"])
def test_unhandled_error_logs_once_and_preserves_response_id_and_status(
    logging_settings: Settings, capsys: pytest.CaptureFixture[str], after_response_start: bool
) -> None:
    app = create_app(logging_settings)

    async def fail() -> None:
        raise RuntimeError("synthetic-private-exception")

    @app.get("/fail")
    async def failing_route() -> Response:
        if after_response_start:
            return Response(status_code=202, background=BackgroundTask(fail))
        await fail()
        raise AssertionError("fail should raise")

    response = TestClient(app, raise_server_exceptions=False).get(
        "/fail", headers={"X-Request-Id": "known-id"}
    )

    output = capsys.readouterr().out
    record = json.loads(output)
    assert response.status_code == record["status_code"] == (202 if after_response_start else 500)
    assert response.headers["X-Request-Id"] == record["request_id"] == "known-id"
    assert record["event"] == "request_failed"
    assert record["level"] == "error"
    assert record["path"] == "/fail"
    assert record["error_type"] == "RuntimeError"
    assert record["duration_ms"] >= 0
    assert "synthetic-private-exception" not in output


def test_uvicorn_skips_an_error_already_logged_by_request_middleware(
    logging_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    app = create_app(logging_settings)

    @app.get("/fail")
    async def fail() -> None:
        raise RuntimeError("synthetic-exception-secret")

    with pytest.raises(RuntimeError, match="synthetic-exception-secret") as raised:
        TestClient(app).get("/fail", headers={"X-Request-Id": "review-check-1"})

    logging.getLogger("uvicorn.error").error(
        "Exception in ASGI application\n", exc_info=raised.value
    )

    output = capsys.readouterr()
    record = json.loads(output.out)
    assert record["event"] == "request_failed"
    assert record["request_id"] == "review-check-1"
    assert record["status_code"] == 500
    assert "synthetic-exception-secret" not in output.out + output.err


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True], ids=["normal", "exception"])
async def test_context_is_cleared_on_request_entry_and_exit(
    logging_settings: Settings, capsys: pytest.CaptureFixture[str], fails: bool
) -> None:
    app = create_app(logging_settings)

    @app.get("/context")
    async def context() -> None:
        assert get_contextvars() == {"method": "GET", "request_id": "current"}
        if fails:
            raise RuntimeError("route failure")

    bind_contextvars(stale="synthetic-stale-context", request_id="previous")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        if fails:
            with pytest.raises(RuntimeError, match="route failure"):
                await client.get("/context", headers={"X-Request-Id": "current"})
        else:
            response = await client.get("/context", headers={"X-Request-Id": "current"})
            assert response.status_code == 200

    assert get_contextvars() == {}
    assert "synthetic-stale-context" not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_overlapping_requests_keep_separate_contexts(
    logging_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    app = create_app(logging_settings)
    barrier = asyncio.Barrier(2)

    @app.api_route("/overlap", methods=["GET", "POST"])
    async def overlap() -> None:
        await asyncio.wait_for(barrier.wait(), timeout=5)
        structlog.get_logger().info("nested_call")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        responses = await asyncio.gather(
            client.get("/overlap", headers={"X-Request-Id": "first"}),
            client.post("/overlap", headers={"X-Request-Id": "second"}),
        )

    assert [response.headers["X-Request-Id"] for response in responses] == ["first", "second"]
    output = capsys.readouterr().out
    records = [json.loads(line) for line in output.splitlines()]
    assert len(records) == 4
    for event in ("nested_call", "request_handled"):
        assert {(r["request_id"], r["method"]) for r in records if r["event"] == event} == {
            ("first", "GET"),
            ("second", "POST"),
        }
