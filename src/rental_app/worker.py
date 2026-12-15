"""Separate local worker process sharing the API's PostgreSQL state."""

import asyncio
import signal
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from typing import cast

import asyncpg

from rental_app.booking_broker import run_broker
from rental_app.booking_mail import run_mail
from rental_app.catalog.broker import run_catalog
from rental_app.catalog.valkey import ValkeyTariffCache
from rental_app.config import get_settings
from rental_app.contracts.pdf_jobs import run_worker
from rental_app.contracts.pdf_render import resolve_font
from rental_app.logging import configure_logging


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    if settings.rabbitmq_url is None:
        raise RuntimeError("RABBITMQ_URL is required for the separate worker")
    dsn = "postgresql://" + str(settings.database_url).split("://", 1)[1]
    wake = asyncio.Event()
    shutdown = asyncio.Event()
    with suppress(NotImplementedError):
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, shutdown.set)
    async with asyncpg.create_pool(
        dsn, min_size=1, max_size=5, timeout=5, command_timeout=10
    ) as pool:

        @asynccontextmanager
        async def connections() -> AsyncIterator[asyncpg.Connection]:
            async with pool.acquire(timeout=5) as proxy:
                yield cast(asyncpg.Connection, proxy)

        async with AsyncExitStack() as resources:
            cache = None
            if settings.catalog_valkey_url is not None:
                cache = ValkeyTariffCache(
                    str(settings.catalog_valkey_url), settings.catalog_cache_ttl_seconds
                )
                resources.push_async_callback(cache.close)
            tasks = await resources.enter_async_context(asyncio.TaskGroup())
            running = [
                tasks.create_task(
                    run_broker(connections, settings.rabbitmq_url.get_secret_value(), wake)
                ),
                tasks.create_task(
                    run_mail(
                        connections,
                        settings.smtp_host,
                        settings.smtp_port,
                        settings.smtp_max_attempts,
                    )
                ),
                tasks.create_task(
                    run_worker(connections, resolve_font(settings.local_pdf_font_path), wake=wake)
                ),
            ]
            if cache is not None:
                running.append(
                    tasks.create_task(
                        run_catalog(connections, settings.rabbitmq_url.get_secret_value(), cache)
                    )
                )
            await shutdown.wait()
            for task in running:
                task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
