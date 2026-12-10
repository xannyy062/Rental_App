"""Index the tenant booking list.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SELECT ... WHERE tenant_id = $1 ORDER BY created_at DESC, id DESC LIMIT $2.
    op.execute(
        "CREATE INDEX bookings_tenant_created_id_idx "
        "ON bookings (tenant_id, created_at DESC, id DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX bookings_tenant_created_id_idx")
