"""Persist complaint subjects and moderation decisions without losing history.

Revision ID: 0016
Revises: 0015
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE complaints (
            id uuid PRIMARY KEY,
            author_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            booking_id uuid REFERENCES bookings(id) ON DELETE RESTRICT,
            listing_id uuid REFERENCES listings(id) ON DELETE RESTRICT,
            account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
            reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 2000),
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK (num_nonnulls(booking_id,listing_id,account_id) = 1)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX complaints_author_cursor_idx
            ON complaints (author_id,created_at DESC,id DESC)
        """
    )
    op.execute("CREATE INDEX complaints_booking_idx ON complaints (booking_id)")
    op.execute(
        """
        CREATE TABLE moderation_case_decisions (
            id uuid PRIMARY KEY,
            complaint_id uuid NOT NULL UNIQUE REFERENCES complaints(id) ON DELETE RESTRICT,
            moderator_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            action text NOT NULL CHECK (action IN
                ('REJECT','HIDE_LISTING','BLOCK_ACCOUNT','CANCEL_BOOKING','REFUND_BOOKING')),
            reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 1000),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE account_status_decisions (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            moderator_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            complaint_id uuid REFERENCES complaints(id) ON DELETE RESTRICT,
            outcome text NOT NULL CHECK (outcome IN ('BLOCK','UNBLOCK')),
            reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 1000),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        ALTER TABLE listing_visibility_decisions
            ADD COLUMN complaint_id uuid REFERENCES complaints(id) ON DELETE RESTRICT,
            DROP CONSTRAINT listing_visibility_decisions_outcome_check,
            ADD CONSTRAINT listing_visibility_decisions_outcome_check CHECK
                (outcome IN ('HIDE','RESTORE','MODERATOR_HIDE','ALLOW_RESTORE'))
        """
    )


def downgrade() -> None:
    # Retain owner history only: earlier code cannot represent moderation outcomes.
    op.execute(
        """
        DELETE FROM listing_visibility_decisions WHERE outcome IN ('MODERATOR_HIDE','ALLOW_RESTORE')
        """
    )
    op.execute(
        """
        ALTER TABLE listing_visibility_decisions
            DROP COLUMN complaint_id,
            DROP CONSTRAINT listing_visibility_decisions_outcome_check,
            ADD CONSTRAINT listing_visibility_decisions_outcome_check
                CHECK (outcome IN ('HIDE','RESTORE'))
        """
    )
    op.execute("DROP TABLE account_status_decisions")
    op.execute("DROP TABLE moderation_case_decisions")
    op.execute("DROP TABLE complaints")
