"""Store repeatable booking results atomically with the reservation.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE idempotency_keys (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            operation text NOT NULL CHECK (btrim(operation) <> ''),
            client_key text NOT NULL CHECK (length(btrim(client_key)) BETWEEN 1 AND 128),
            request_digest text NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
            response_status integer NOT NULL CHECK (response_status = 201),
            resource_id uuid NOT NULL REFERENCES bookings(id) ON DELETE RESTRICT,
            response_body jsonb NOT NULL CHECK (jsonb_typeof(response_body) = 'object'),
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            CONSTRAINT idempotency_keys_owner_operation_key
                UNIQUE (account_id, operation, client_key),
            CONSTRAINT idempotency_keys_time_ordered CHECK (created_at < expires_at)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE idempotency_keys")
