"""Persist booking events and independent notification delivery state."""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE outbox_events (
            id uuid PRIMARY KEY REFERENCES booking_status_changes(id) ON DELETE RESTRICT,
            event_type text NOT NULL CHECK (event_type IN ('BookingConfirmed','BookingWithdrawn')),
            aggregate_id uuid NOT NULL REFERENCES bookings(id) ON DELETE RESTRICT,
            listing_id uuid NOT NULL REFERENCES listings(id) ON DELETE RESTRICT,
            availability_unit_id uuid NOT NULL REFERENCES rental_units(id) ON DELETE RESTRICT,
            occurred_at timestamptz NOT NULL,
            published_at timestamptz,
            next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            lease_token uuid,
            lease_until timestamptz,
            CHECK ((lease_token IS NULL) = (lease_until IS NULL))
        )
        """)
    op.execute("""
        CREATE INDEX outbox_pending_idx ON outbox_events(next_attempt_at,id)
        WHERE published_at IS NULL
        """)
    op.execute("ALTER TABLE in_app_notifications ALTER COLUMN message_id DROP NOT NULL")
    op.execute("""
        ALTER TABLE in_app_notifications ADD COLUMN event_id uuid
            REFERENCES outbox_events(id) ON DELETE RESTRICT,
            ADD CONSTRAINT notification_source_check CHECK (
                (message_id IS NOT NULL) <> (event_id IS NOT NULL)
            ),
            ADD CONSTRAINT notification_recipient_event_unique UNIQUE(recipient_id,event_id)
        """)
    op.execute("""
        CREATE TABLE booking_mail_deliveries (
            id uuid PRIMARY KEY,
            event_id uuid NOT NULL REFERENCES outbox_events(id) ON DELETE RESTRICT,
            recipient_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','DONE','DEAD')),
            attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 4),
            next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            lease_token uuid,
            lease_until timestamptz,
            completed_at timestamptz,
            dlq_published_at timestamptz,
            UNIQUE(event_id,recipient_id),
            CHECK ((lease_token IS NULL) = (lease_until IS NULL))
        )
        """)
    op.execute("""
        CREATE INDEX booking_mail_pending_idx ON booking_mail_deliveries(next_attempt_at,id)
        WHERE status = 'PENDING' OR (status = 'DEAD' AND dlq_published_at IS NULL)
        """)


def downgrade() -> None:
    op.execute("DROP TABLE booking_mail_deliveries")
    # Booking notices and async delivery history are lost by this downgrade.
    op.execute("DELETE FROM in_app_notifications WHERE event_id IS NOT NULL")
    op.execute("""
        ALTER TABLE in_app_notifications DROP CONSTRAINT notification_source_check,
            DROP CONSTRAINT notification_recipient_event_unique, DROP COLUMN event_id,
            ALTER COLUMN message_id SET NOT NULL
        """)
    op.execute("DROP TABLE outbox_events")
