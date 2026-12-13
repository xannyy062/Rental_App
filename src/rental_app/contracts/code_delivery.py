"""Synthetic-only SMTP-free delivery adapter for a local classroom run."""

import asyncio
import os
from contextlib import suppress
from email.message import EmailMessage
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time
from uuid import UUID

from asyncpg import InterfaceError, PostgresError, Record

from rental_app.bookings.v1_booking import Connections
from rental_app.contracts.signatures import CodeSecrets

NEXT_CODE = """
    SELECT s.id,s.contract_version_id,s.account_id,a.email FROM signature_codes AS s
    JOIN accounts AS a ON a.id=s.account_id
    JOIN contract_versions AS v ON v.id=s.contract_version_id
    JOIN rental_agreements AS ra ON ra.id=v.contract_id
    JOIN bookings AS b ON b.id=ra.booking_id
    WHERE s.delivered_at IS NULL AND s.invalidated_at IS NULL
      AND s.expires_at > clock_timestamp() AND b.deadline_at > clock_timestamp()
      AND b.status='PAID' AND a.email ~ '^[A-Za-z0-9._+-]+@example[.](com|net|org)$'
    ORDER BY s.issued_at,s.id LIMIT 1 FOR UPDATE OF s SKIP LOCKED
"""


def persist_demo_message(spool: Path, row: Record, code: str) -> None:
    spool.mkdir(parents=True, exist_ok=True, mode=0o700)
    ident: UUID = row["id"]
    message = EmailMessage()
    message["To"] = row["email"]
    message["From"] = "rental-app@example.net"
    message["Subject"] = "Rental App: demo contract signature"
    message.set_content(f"Local demonstration only. Code: {code}\n")
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(dir=spool, prefix=".delivery-", delete=False) as file:
            temporary = Path(file.name)
            file.write(message.as_bytes())
        os.replace(temporary, spool / f"{ident}.eml")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def remove_expired_messages(spool: Path) -> None:
    cutoff = time() - 15 * 60
    for file in spool.glob("*.eml"):
        with suppress(FileNotFoundError):
            try:
                UUID(file.stem)
            except ValueError:
                continue
            if file.stat().st_mtime < cutoff:
                file.unlink()


async def deliver_one(connections: Connections, secrets: CodeSecrets, spool: Path) -> bool:
    async with connections() as connection, connection.transaction():
        row = await connection.fetchrow(NEXT_CODE)
        if row is None:
            return False
        code = secrets.code(row["id"], row["contract_version_id"], row["account_id"])
        await asyncio.to_thread(persist_demo_message, spool, row, code)
        await connection.execute(
            "UPDATE signature_codes SET delivered_at=clock_timestamp() WHERE id=$1", row["id"]
        )
        return True


async def run_code_delivery(connections: Connections, secrets: CodeSecrets, spool: Path) -> None:
    while True:
        try:
            await asyncio.to_thread(remove_expired_messages, spool)
            if await deliver_one(connections, secrets, spool):
                continue
        except (OSError, PostgresError, InterfaceError, TimeoutError):
            # Keep the job for the next poll. Never log its code or recipient.
            pass
        await asyncio.sleep(1)
