"""Persist the amenities directory and owner visibility history.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE amenities (
            id uuid PRIMARY KEY,
            code text NOT NULL UNIQUE CHECK (code ~ '^[a-z][a-z0-9_]{0,39}$'),
            name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE listing_visibility_decisions (
            id uuid PRIMARY KEY,
            listing_id uuid NOT NULL REFERENCES listings(id) ON DELETE RESTRICT,
            actor_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            outcome text NOT NULL CHECK (outcome IN ('HIDE','RESTORE')),
            reason text CHECK (reason IS NULL OR length(btrim(reason)) BETWEEN 1 AND 1000),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE listing_visibility_decisions")
    op.execute("DROP TABLE amenities")
    # Downgrade restores structure only; catalog and history rows are deleted.
