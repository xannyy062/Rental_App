"""Persist immutable contract input and initial PDF work.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

CREATE_TABLES = (
    """
    CREATE TABLE rental_agreements (
        id uuid PRIMARY KEY,
        booking_id uuid NOT NULL UNIQUE REFERENCES bookings(id) ON DELETE RESTRICT,
        status text NOT NULL CHECK (status IN ('DRAFT', 'SIGNED', 'VOID')),
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE contract_versions (
        id uuid PRIMARY KEY,
        contract_id uuid NOT NULL REFERENCES rental_agreements(id) ON DELETE RESTRICT,
        version_number integer NOT NULL CHECK (version_number > 0),
        content_digest text NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
        snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot) = 'object'),
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT contract_versions_number_unique UNIQUE (contract_id, version_number)
    )
    """,
    """
    CREATE TABLE pdf_generations (
        id uuid PRIMARY KEY,
        contract_version_id uuid NOT NULL REFERENCES contract_versions(id) ON DELETE RESTRICT,
        kind text NOT NULL CHECK (kind IN ('INITIAL', 'FINAL')),
        status text NOT NULL CHECK (status IN ('GENERATING', 'READY', 'FAILED')),
        attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
        next_attempt_at timestamptz NOT NULL,
        lease_until timestamptz,
        error_code text,
        storage_key text,
        file_digest text CHECK (file_digest IS NULL OR file_digest ~ '^[0-9a-f]{64}$'),
        prepared_at timestamptz,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT pdf_generations_kind_unique UNIQUE (contract_version_id, kind),
        CONSTRAINT pdf_generations_ready_artifact CHECK (
            status <> 'READY' OR (
                storage_key IS NOT NULL AND btrim(storage_key) <> ''
                AND file_digest IS NOT NULL AND prepared_at IS NOT NULL
            )
        )
    )
    """,
)


def upgrade() -> None:
    for sql in CREATE_TABLES:
        op.execute(sql)
    op.execute(
        """
        CREATE INDEX pdf_generations_pending_idx
        ON pdf_generations (next_attempt_at, id) WHERE status = 'GENERATING'
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE pdf_generations")
    op.execute("DROP TABLE contract_versions")
    op.execute("DROP TABLE rental_agreements")
    # Downgrade drops generated metadata and stored snapshots; it restores schema only.
