"""Persist immutable virtual payment receipts and return operations.

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE payment_operations (
            id uuid PRIMARY KEY,
            booking_id uuid NOT NULL REFERENCES bookings(id) ON DELETE RESTRICT,
            operation text NOT NULL CHECK (operation IN
                ('HOLD','REFUND','PAYOUT','COMMISSION','REVERSE_PAYOUT','REVERSE_COMMISSION')),
            amount numeric(14,2) NOT NULL CHECK (amount >= 0),
            currency text NOT NULL DEFAULT 'RUB' CHECK (currency = 'RUB'),
            actor_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (booking_id, operation),
            CHECK (amount > 0 OR operation IN ('COMMISSION', 'REVERSE_COMMISSION'))
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE payment_operations")
