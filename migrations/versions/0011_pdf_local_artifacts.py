"""Private PostgreSQL artifacts and leases for the local PDF adapter.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE pdf_generations
          ADD COLUMN local_payload bytea,
          ADD COLUMN lease_token uuid,
          ADD COLUMN cycle_attempt_count integer NOT NULL DEFAULT 0
            CHECK (cycle_attempt_count BETWEEN 0 AND 4),
          ADD COLUMN signature_marks jsonb,
          ADD CONSTRAINT local_pdf_payload_valid CHECK (
            local_payload IS NULL OR (status = 'READY' AND
              octet_length(local_payload) BETWEEN 1 AND 4194304)),
          ADD CONSTRAINT pdf_signature_marks_valid CHECK (
            signature_marks IS NULL OR jsonb_typeof(signature_marks) = 'object')
        """
    )


def downgrade() -> None:
    # Old schema cannot use local bodies; restore jobs, not downloaded bytes or marks.
    op.execute(
        """
        UPDATE pdf_generations SET status = 'GENERATING',
          storage_key = NULL, local_payload = NULL,
          file_digest = NULL, prepared_at = NULL, lease_until = NULL, next_attempt_at = now()
        WHERE local_payload IS NOT NULL
        """
    )
    op.execute(
        """
        ALTER TABLE pdf_generations DROP COLUMN signature_marks, DROP COLUMN cycle_attempt_count,
          DROP COLUMN lease_token, DROP COLUMN local_payload
        """
    )
