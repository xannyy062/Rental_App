"""Expand booking storage with known transition history.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

STATUSES = "'PENDING','CONFIRMED','PAID','SIGNED','COMPLETED','REJECTED','EXPIRED','CANCELLED'"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE booking_status_changes (
            id uuid PRIMARY KEY,
            booking_id uuid NOT NULL REFERENCES bookings(id) ON DELETE RESTRICT,
            actor_id uuid REFERENCES accounts(id) ON DELETE SET NULL,
            old_status text CHECK (old_status IN ({STATUSES})),
            new_status text NOT NULL CHECK (new_status IN ({STATUSES})),
            reason text CHECK (reason IS NULL OR length(btrim(reason)) BETWEEN 1 AND 1000),
            created_at timestamptz NOT NULL,
            CONSTRAINT booking_status_changes_distinct
                CHECK (old_status IS DISTINCT FROM new_status)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX booking_status_changes_booking_created_idx
            ON booking_status_changes (booking_id, created_at, id)
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX booking_status_changes_initial_once_idx
            ON booking_status_changes (booking_id) WHERE old_status IS NULL
        """
    )
    # Do not infer missing transitions for a pre-existing non-PENDING booking.
    op.execute(
        """
        INSERT INTO booking_status_changes (id, booking_id, actor_id, new_status, created_at)
        SELECT gen_random_uuid(), id, tenant_id, 'PENDING', created_at
        FROM bookings WHERE status = 'PENDING'
        """
    )
    op.execute(
        """
        CREATE FUNCTION record_booking_initial_status() RETURNS trigger
        LANGUAGE plpgsql
        AS $body$
        BEGIN
            INSERT INTO booking_status_changes (id, booking_id, actor_id, new_status, created_at)
            VALUES (gen_random_uuid(), NEW.id, NEW.tenant_id, NEW.status, NEW.created_at);
            RETURN NEW;
        END;
        $body$
        """
    )
    op.execute(
        """
        CREATE TRIGGER bookings_record_initial_status
            AFTER INSERT ON bookings FOR EACH ROW
            WHEN (NEW.status = 'PENDING') EXECUTE FUNCTION record_booking_initial_status()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER bookings_record_initial_status ON bookings")
    op.execute("DROP FUNCTION record_booking_initial_status()")
    # Downgrade restores the old schema; audit entries in the new table cannot be restored.
    op.execute("DROP TABLE booking_status_changes")
