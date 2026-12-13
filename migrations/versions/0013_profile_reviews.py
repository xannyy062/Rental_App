"""Store one public review per participant of a completed booking.

Revision ID: 0013
Revises: 0012
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE reviews (
            id uuid PRIMARY KEY,
            booking_id uuid NOT NULL REFERENCES bookings(id) ON DELETE RESTRICT,
            author_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            recipient_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            rating integer NOT NULL CHECK (rating BETWEEN 1 AND 5),
            body text CHECK (body IS NULL OR length(btrim(body)) BETWEEN 1 AND 2000),
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT reviews_distinct_parties CHECK (author_id <> recipient_id),
            CONSTRAINT reviews_one_per_side UNIQUE (booking_id, author_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX reviews_recipient_created_idx "
        "ON reviews (recipient_id, created_at DESC, id DESC)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE reviews")
