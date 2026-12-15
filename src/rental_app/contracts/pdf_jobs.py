"""Transactional, recoverable local PDF jobs and participant-only artifact access."""

import asyncio
from collections.abc import Callable
from contextlib import suppress
from hashlib import sha256
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

import structlog
from asyncpg import Connection, InterfaceError, PostgresError, Record

from rental_app.bookings.v1_booking import Connections
from rental_app.contracts.pdf_render import PdfKind, render_contract

logger = structlog.get_logger()

SELECT_PARTICIPANT_JOB = """
    SELECT b.status AS booking_status, b.deadline_at, p.id, p.status, p.attempt_count,
        p.signature_marks, p.local_payload
    FROM bookings AS b JOIN rental_agreements AS a ON a.booking_id = b.id
    JOIN LATERAL (
        SELECT id FROM contract_versions WHERE contract_id = a.id
        ORDER BY version_number DESC LIMIT 1
    ) AS version ON TRUE
    LEFT JOIN pdf_generations AS p ON p.contract_version_id = version.id AND p.kind = $3
    WHERE b.id = $1 AND b.confirmed_at IS NOT NULL AND ($2 = b.landlord_id OR $2 = b.tenant_id)
"""
SELECT_DOWNLOAD_JOB = SELECT_PARTICIPANT_JOB.replace(
    "($2 = b.landlord_id OR $2 = b.tenant_id)",
    """(
        $2 IN (b.landlord_id,b.tenant_id) OR EXISTS (
            SELECT FROM accounts AS viewer
            JOIN complaints AS subject ON subject.booking_id=b.id
            LEFT JOIN moderation_case_decisions AS decision ON decision.complaint_id=subject.id
            WHERE viewer.id=$2 AND viewer.is_moderator AND viewer.status='ACTIVE'
              AND decision.id IS NULL
        )
    )""",
)


CLAIM_NEXT = """
    WITH candidate AS (
        SELECT id FROM pdf_generations WHERE status = 'GENERATING'
          AND next_attempt_at <= clock_timestamp()
          AND (lease_until IS NULL OR lease_until <= clock_timestamp())
        ORDER BY next_attempt_at, id FOR UPDATE SKIP LOCKED LIMIT 1
    ), claimed AS (
        UPDATE pdf_generations AS p SET lease_token = $1,
            lease_until = clock_timestamp() + interval '45 seconds'
        FROM candidate WHERE p.id = candidate.id
        RETURNING p.id, p.kind, p.contract_version_id, p.signature_marks
    )
    SELECT claimed.*, v.snapshot FROM claimed
    JOIN contract_versions AS v ON v.id = claimed.contract_version_id
"""

MARK_READY = """
    UPDATE pdf_generations SET local_payload = $3, status = 'READY',
        storage_key = 'postgresql:pdf:' || id::text, file_digest = $4,
        prepared_at = clock_timestamp(), lease_token = NULL, lease_until = NULL,
        error_code = NULL, cycle_attempt_count = cycle_attempt_count + 1,
        attempt_count = attempt_count + 1
    WHERE id = $1 AND lease_token = $2 AND status = 'GENERATING'
"""

MARK_FAILURE = """
    UPDATE pdf_generations SET
        status = CASE WHEN cycle_attempt_count = 3 THEN 'FAILED' ELSE 'GENERATING' END,
        next_attempt_at = clock_timestamp() + make_interval(
            secs => CASE cycle_attempt_count WHEN 0 THEN 10 WHEN 1 THEN 30 ELSE 60 END),
        lease_token = NULL, lease_until = NULL, error_code = 'LOCAL_RENDER_FAILED',
        cycle_attempt_count = cycle_attempt_count + 1, attempt_count = attempt_count + 1
    WHERE id = $1 AND lease_token = $2 AND status = 'GENERATING'
"""


class PdfNotFoundError(ValueError):
    """The confirmed agreement is not accessible to this actor."""


class PdfWrongStateError(ValueError):
    """The requested file or retry is unavailable in this state."""


class PdfJobs:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def download(self, booking: UUID, actor: UUID, kind: PdfKind) -> bytes:
        row = await self.connection.fetchrow(SELECT_DOWNLOAD_JOB, booking, actor, kind)
        if row is None:
            raise PdfNotFoundError
        if row["status"] != "READY" or row["local_payload"] is None:
            raise PdfWrongStateError
        return bytes(row["local_payload"])

    async def retry(self, booking: UUID, actor: UUID, kind: PdfKind) -> Record:
        async with self.connection.transaction():
            # Match the locking order of the payment/signature transitions.
            await self.connection.fetchval(
                "SELECT id FROM bookings WHERE id = $1 AND ($2 = tenant_id OR $2 = landlord_id)"
                " FOR UPDATE",
                booking,
                actor,
            )
            row = await self.connection.fetchrow(SELECT_PARTICIPANT_JOB, booking, actor, kind)
            if row is None:
                raise PdfNotFoundError
            if row["status"] != "FAILED":
                raise PdfWrongStateError
            if kind == "INITIAL":
                instant = await self.connection.fetchval("SELECT clock_timestamp()")
                if row["booking_status"] != "CONFIRMED" or instant >= row["deadline_at"]:
                    raise PdfWrongStateError
            elif row["signature_marks"] is None:
                raise PdfWrongStateError
            queued = await self.connection.fetchrow(
                """
                UPDATE pdf_generations SET status = 'GENERATING', cycle_attempt_count = 0,
                    next_attempt_at = clock_timestamp(), lease_until = NULL, lease_token = NULL,
                    error_code = NULL
                WHERE id = $1 AND status = 'FAILED' RETURNING id, kind, status
                """,
                row["id"],
            )
            if queued is None:
                raise PdfWrongStateError
            return queued


async def process_one(
    connections: Connections,
    font: Path,
    *,
    render: Callable[[str, PdfKind, str | None, Path], bytes] = render_contract,
) -> bool:
    token = uuid4()
    async with connections() as connection:
        task = await connection.fetchrow(CLAIM_NEXT, token)
    if task is None:
        return False

    kind = cast(PdfKind, task["kind"])
    try:
        # The renderer bounds input, page count, image dimensions and encoded output.
        result = await asyncio.to_thread(
            render, task["snapshot"], kind, task["signature_marks"], font
        )
    except (ValueError, KeyError, TypeError, OSError):
        # Do not log paths, snapshots, opaque case identifiers or private text.
        logger.warning("local_pdf_job_render_failed")
        async with connections() as connection:
            await connection.execute(MARK_FAILURE, task["id"], token)
    else:
        async with connections() as connection:
            await connection.execute(
                MARK_READY, task["id"], token, result, sha256(result).hexdigest()
            )
    return True


async def run_worker(
    connections: Connections, font: Path, *, wake: asyncio.Event | None = None
) -> None:
    while True:
        try:
            if await process_one(connections, font):
                continue
        except (PostgresError, InterfaceError, OSError, TimeoutError):
            logger.warning("local_pdf_worker_database_unavailable")
        if wake is None:
            await asyncio.sleep(0.5)
        else:
            with suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), timeout=0.5)
            wake.clear()
