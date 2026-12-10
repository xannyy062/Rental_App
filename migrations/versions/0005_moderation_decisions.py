"""Persist access-controlled decisions on listing versions.

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE moderation_decisions (
            id uuid PRIMARY KEY,
            listing_version_id uuid NOT NULL UNIQUE
                REFERENCES listing_versions(id) ON DELETE RESTRICT,
            moderator_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            outcome text NOT NULL CHECK (outcome IN ('APPROVED','REJECTED','CHANGES_REQUESTED')),
            reason text CHECK (reason IS NULL OR length(btrim(reason)) BETWEEN 1 AND 1000),
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT moderation_decisions_required_reason
                CHECK (outcome = 'APPROVED' OR reason IS NOT NULL)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE moderation_decisions")
