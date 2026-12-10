import asyncio
import os
import subprocess
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from rental_app.bookings.adapters.demo_catalog import DEMO_LISTING_ID, DEMO_TENANT_ID

ROOT = Path(__file__).resolve().parents[1]
PSQL = (
    "exec",
    "-T",
    "db",
    "psql",
    "-XAt",
    "-U",
    "rental",
    "-d",
    "rental_lr04_demo",
    "-v",
    "ON_ERROR_STOP=1",
)


@pytest.fixture(scope="module")
def compose() -> Iterator[Callable[..., str]]:
    if os.getenv("RUN_POSTGRES_APP_TESTS") != "1":
        pytest.skip("Set RUN_POSTGRES_APP_TESTS=1 to run the Docker Compose HTTP tests")

    project = f"rental-lr04-test-{uuid4().hex[:8]}"

    def run(*args: str, stdin: str | None = None) -> str:
        result = subprocess.run(
            ["docker", "compose", "-f", "compose.postgres.yaml", "-p", project, *args],
            cwd=ROOT,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
            check=False,
        )
        assert result.returncode == 0, f"Compose {args}:\n{result.stdout}\n{result.stderr}"
        return result.stdout.strip()

    try:
        run("up", "-d", "--wait", "--wait-timeout", "60", "db")
        run("build", "api")
        run("run", "-T", "--rm", "--no-deps", "api", "alembic", "upgrade", "head")
        run(*PSQL, stdin=(ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8"))
        yield run
    finally:
        run("down", "--volumes")


def start_api(compose: Callable[..., str]) -> list[str]:
    compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "60", "--scale", "api=2", "api")
    return [f"http://{compose('port', '--index', str(index), 'api', '8080')}" for index in (1, 2)]


@pytest.mark.asyncio
async def test_shared_postgres_calendar_survives_api_restart(compose: Callable[..., str]) -> None:
    urls = start_api(compose)
    assert len(set(urls)) == 2
    start = datetime.now(UTC).date() + timedelta(days=3)
    end = start + timedelta(days=2)
    payload = {
        "tenant_id": str(DEMO_TENANT_ID),
        "listing_id": str(DEMO_LISTING_ID),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "rental_type": "daily",
    }

    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        responses = await asyncio.gather(
            *(client.post(f"{urls[index % 2]}/bookings", json=payload) for index in range(20))
        )
        statuses = sorted(response.status_code for response in responses)
        assert statuses == [201, *([409] * 19)], [
            (response.status_code, response.text) for response in responses
        ]
        created = next(response.json() for response in responses if response.status_code == 201)
        assert created["status"] == "PENDING"
        assert created["total_price"] == "5001.00"

        statement = """
            SELECT (SELECT count(*) FROM bookings), (SELECT count(*) FROM blocked_periods),
                bookings.id, blocked_periods.active, blocked_periods.period
            FROM bookings JOIN blocked_periods ON blocked_periods.booking_id = bookings.id;
        """
        expected = f"1|1|{created['id']}|t|[{start},{end})"
        assert compose(*PSQL, "-c", statement) == expected

        compose("stop", "api")
        for url in start_api(compose):
            repeat = await client.post(f"{url}/bookings", json=payload)
            assert repeat.status_code == 409
            assert repeat.json() == {"detail": "Dates already booked"}
        assert compose(*PSQL, "-c", statement) == expected
    print("20 requests: HTTP 201 x 1, HTTP 409 x 19; PostgreSQL: 1 booking and 1 block.")
    print("After restarting both APIs: HTTP 409 on both; PostgreSQL rows unchanged.")
