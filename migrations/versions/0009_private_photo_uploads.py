"""Store private temporary photo uploads.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE photo_uploads (
            id uuid PRIMARY KEY,
            owner_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            normalized_jpeg bytea NOT NULL
                CHECK (octet_length(normalized_jpeg) BETWEEN 1 AND 3145728),
            width integer NOT NULL CHECK (width BETWEEN 1 AND 1920),
            height integer NOT NULL CHECK (height BETWEEN 1 AND 1920),
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL DEFAULT (now() + interval '24 hours'),
            CHECK (expires_at > created_at)
        )
        """
    )
    op.execute("CREATE INDEX photo_uploads_owner_expiry_idx ON photo_uploads(owner_id, expires_at)")


def downgrade() -> None:
    op.execute("DROP TABLE photo_uploads")
