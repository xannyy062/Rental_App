"""Allow SMTP delivery to recover from the ten-minute NFR-02 outage."""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE booking_mail_deliveries
        DROP CONSTRAINT booking_mail_deliveries_attempts_check,
        ADD CONSTRAINT booking_mail_deliveries_attempts_check CHECK (attempts BETWEEN 0 AND 32)
        """)


def downgrade() -> None:
    # Refuse a lossy downgrade if delivery history contains more than four attempts.
    op.execute("""
        ALTER TABLE booking_mail_deliveries
        DROP CONSTRAINT booking_mail_deliveries_attempts_check,
        ADD CONSTRAINT booking_mail_deliveries_attempts_check CHECK (attempts BETWEEN 0 AND 4)
        """)
