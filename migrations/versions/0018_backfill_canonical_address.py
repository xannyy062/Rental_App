"""Backfill and validate the mirror, retaining the original key.

Revision ID: 0018
Revises: 0017
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        UPDATE rental_units SET canonical_address=normalized_address
        WHERE canonical_address IS DISTINCT FROM normalized_address
        """
    )
    op.execute(
        """
        ALTER TABLE rental_units ADD CONSTRAINT rental_units_canonical_address_present
        CHECK (canonical_address IS NOT NULL AND btrim(canonical_address) <> '') NOT VALID
        """
    )
    op.execute(
        "ALTER TABLE rental_units VALIDATE CONSTRAINT rental_units_canonical_address_present"
    )
    # Protect INSERT INTO rental_units from duplicate keys for the same landlord.
    op.execute(
        """
        CREATE UNIQUE INDEX rental_units_canonical_address_unique
        ON rental_units (landlord_id, canonical_address)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX rental_units_canonical_address_unique")
    op.execute("ALTER TABLE rental_units DROP CONSTRAINT rental_units_canonical_address_present")
    # Retain copied values while the compatible mirror is still installed.
