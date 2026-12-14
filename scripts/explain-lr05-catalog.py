"""Explain the same parametrized public query as the local load scenario."""

import asyncio
import os
from datetime import date
from urllib.parse import urlsplit

import asyncpg

from rental_app.catalog.postgres import PUBLIC_CATALOG

ARGS = (
    "Benchmark",
    None,
    "daily",
    None,
    None,
    date(2090, 2, 1),
    date(2090, 2, 3),
    None,
    None,
    [],
    None,
    20,
)


async def main() -> None:
    dsn = os.environ["DATABASE_URL"]
    target = urlsplit(dsn)
    if target.hostname not in {"127.0.0.1", "localhost"} or target.path != "/rental_lr05_load":
        raise ValueError("Use the disposable local rental_lr05_load database")
    connection = await asyncpg.connect(dsn, command_timeout=60)
    try:
        for index_enabled in (True, False):
            async with connection.transaction():
                if not index_enabled:
                    await connection.execute("SET LOCAL enable_indexscan = off")
                    await connection.execute("SET LOCAL enable_indexonlyscan = off")
                    await connection.execute("SET LOCAL enable_bitmapscan = off")
                print(f"\n--- Index scans {'enabled' if index_enabled else 'discouraged'} ---")
                plan = await connection.fetch("EXPLAIN (ANALYZE, BUFFERS) " + PUBLIC_CATALOG, *ARGS)
                print("\n".join(row[0] for row in plan))
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
