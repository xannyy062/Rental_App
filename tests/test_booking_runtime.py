import asyncio
from contextlib import asynccontextmanager
from threading import Event

import pytest

from rental_app.app import create_app
from rental_app.bookings.bootstrap import run_postgres_booking
from rental_app.config import Settings


def test_booking_openapi_is_independent_of_storage_mode() -> None:
    dsn = "postgresql://demo:demo@localhost:5432/rental_app"
    memory = create_app(Settings(database_url=dsn, booking_store="memory"))
    postgres = create_app(Settings(database_url=dsn, booking_store="postgres"))

    assert postgres.openapi() == memory.openapi()


@pytest.mark.asyncio
async def test_cancelled_booking_keeps_connection_until_worker_finishes() -> None:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    unblock = Event()
    finished = Event()
    returned = False

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            nonlocal returned
            try:
                yield object()
            finally:
                returned = True
                assert finished.is_set()

    def reserve(_service):
        loop.call_soon_threadsafe(started.set)
        assert unblock.wait(5)
        finished.set()
        raise ValueError("The completed operation failed")

    task = asyncio.create_task(run_postgres_booking(Pool(), reserve))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert not returned
    finally:
        unblock.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert returned
