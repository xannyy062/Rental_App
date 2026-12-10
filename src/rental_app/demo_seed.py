"""Prepare usable fixture accounts only in the named local LR4 demonstration database."""

import asyncio
from secrets import token_urlsafe
from urllib.parse import urlsplit
from uuid import UUID

import asyncpg

from rental_app.accounts.security import make_hasher
from rental_app.config import Settings, get_settings

DEMO_ACCOUNTS = (
    (UUID("00000000-0000-4000-8000-000000000001"), "tenant", False),
    (UUID("00000000-0000-4000-8000-000000000002"), "landlord", False),
    (UUID("00000000-0000-4000-8000-000000000003"), "moderator", True),
)


def assert_demo_environment(settings: Settings) -> str:
    dsn = "postgresql://" + str(settings.database_url).split("://", 1)[1]
    parsed = urlsplit(dsn)
    if (
        settings.environment != "development"
        or parsed.hostname
        not in {
            "db",
            "127.0.0.1",
            "localhost",
            "::1",
        }
        or parsed.path != "/rental_lr04_v1"
        or parsed.query
    ):
        raise RuntimeError("Fixture credentials are only allowed in the isolated LR4 demo database")
    return dsn


async def prepare_fixture_accounts(connection: asyncpg.Connection, password: str) -> None:
    async with connection.transaction():
        await connection.execute("SELECT pg_advisory_xact_lock(4042026)")
        for account_id, role, is_moderator in DEMO_ACCOUNTS:
            address = f"{role}@example.net"
            old = await connection.fetchval(
                "SELECT email FROM accounts WHERE id = $1 FOR UPDATE", account_id
            )
            if old not in {None, f"{role}@example.test", address}:
                raise RuntimeError("A fixture ID is already assigned to a different account")
            encoded = await asyncio.to_thread(make_hasher().hash, password)
            await connection.execute(
                """
                INSERT INTO accounts (id,email,phone,display_name,password_hash,status,is_moderator)
                VALUES ($1,$2,'demo',$3,$4,'ACTIVE',$5)
                ON CONFLICT (id) DO UPDATE
                SET email=EXCLUDED.email,password_hash=EXCLUDED.password_hash,
                    is_moderator=EXCLUDED.is_moderator
                """,
                account_id,
                address,
                f"Demo {role}",
                encoded,
                is_moderator,
            )
            await connection.execute("DELETE FROM refresh_sessions WHERE account_id=$1", account_id)


async def run() -> None:
    connection = await asyncpg.connect(assert_demo_environment(get_settings()))
    password = token_urlsafe(21)
    try:
        await prepare_fixture_accounts(connection, password)
    finally:
        await connection.close()
    for _, role, _ in DEMO_ACCOUNTS:
        print(f"{role}: {role}@example.net")
    print(f"Temporary synthetic demo password: {password}")


if __name__ == "__main__":
    asyncio.run(run())
