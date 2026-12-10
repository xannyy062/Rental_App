"""Immutable contract snapshot and durable PDF preparation metadata."""

import json
from datetime import datetime
from hashlib import sha256
from uuid import UUID, uuid4

from asyncpg import Connection, Record

INSERT_AGREEMENT = """
    INSERT INTO rental_agreements (id, booking_id, status)
    VALUES ($1, $2, 'DRAFT')
"""
INSERT_VERSION = """
    INSERT INTO contract_versions (id, contract_id, version_number, content_digest, snapshot)
    VALUES ($1,$2,1,$3,$4)
"""
QUEUE_INITIAL_PDF = """
    INSERT INTO pdf_generations (id, contract_version_id, kind, status, next_attempt_at)
    VALUES ($1,$2,'INITIAL','GENERATING',$3)
"""
READ_CONTRACT = """
    SELECT agreement.id, agreement.status, version.id AS version_id,
           initial.status AS initial_status, initial.attempt_count AS initial_attempts,
           final.status AS final_status, final.attempt_count AS final_attempts
    FROM rental_agreements AS agreement JOIN bookings AS b ON b.id = agreement.booking_id
    JOIN LATERAL (
        SELECT v.id FROM contract_versions AS v
        WHERE v.contract_id = agreement.id ORDER BY v.version_number DESC LIMIT 1
    ) AS version ON TRUE
    JOIN pdf_generations AS initial
        ON initial.contract_version_id = version.id AND initial.kind = 'INITIAL'
    LEFT JOIN pdf_generations AS final
        ON final.contract_version_id = version.id AND final.kind = 'FINAL'
    WHERE b.id = $1 AND b.confirmed_at IS NOT NULL AND ($2 = b.tenant_id OR $2 = b.landlord_id)
"""


class PostgresContracts:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def start_initial(self, booking_id: UUID, snapshot: str, queued_at: datetime) -> None:
        # Only the caller owns the transaction; no independent commits are allowed.
        agreement, version, job = uuid4(), uuid4(), uuid4()
        canonical = json.dumps(
            json.loads(snapshot), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        digest = sha256(canonical.encode()).hexdigest()
        await self.connection.execute(INSERT_AGREEMENT, agreement, booking_id)
        await self.connection.execute(INSERT_VERSION, version, agreement, digest, canonical)
        await self.connection.execute(QUEUE_INITIAL_PDF, job, version, queued_at)

    async def read(self, booking_id: UUID, actor_id: UUID) -> Record | None:
        return await self.connection.fetchrow(READ_CONTRACT, booking_id, actor_id)

    async def start_final(
        self,
        booking_id: UUID,
        tenant_signed_at: datetime,
        landlord_signed_at: datetime,
        queued_at: datetime,
    ) -> None:
        row = await self.connection.fetchrow(
            """
            SELECT a.id, v.id AS version_id
            FROM rental_agreements AS a JOIN bookings AS b ON b.id = a.booking_id
            JOIN LATERAL (
                SELECT id FROM contract_versions WHERE contract_id = a.id
                ORDER BY version_number DESC LIMIT 1
            ) AS v ON TRUE
            WHERE b.id = $1 AND b.status = 'SIGNED' AND b.confirmed_at IS NOT NULL
            FOR UPDATE OF a
            """,
            booking_id,
        )
        if row is None:
            raise RuntimeError("Signed booking has no agreement version")
        marks = json.dumps(
            {
                "tenant_signed_at": tenant_signed_at.isoformat(),
                "landlord_signed_at": landlord_signed_at.isoformat(),
            }
        )
        await self.connection.execute(
            "UPDATE rental_agreements SET status = 'SIGNED' WHERE id = $1",
            row["id"],
        )
        await self.connection.execute(
            """
            INSERT INTO pdf_generations
                (id, contract_version_id, kind, status, next_attempt_at, signature_marks)
            VALUES ($1,$2,'FINAL','GENERATING',$3,$4)
            ON CONFLICT (contract_version_id,kind) DO NOTHING
            """,
            uuid4(),
            row["version_id"],
            queued_at,
            marks,
        )
