"""Remove the legacy address key after the writer cutover.

Revision ID: 0019
Revises: 0018
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE rental_units IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT FROM rental_units WHERE canonical_address IS NULL
                    OR btrim(canonical_address) = ''
                    OR canonical_address IS DISTINCT FROM normalized_address
            ) THEN
                RAISE EXCEPTION 'Rental unit address keys are not ready for contract';
            END IF;
        END
        $$
        """
    )
    op.execute("ALTER TABLE rental_units ALTER COLUMN canonical_address SET NOT NULL")
    op.execute("DROP TRIGGER rental_unit_address_bridge ON rental_units")
    op.execute("DROP FUNCTION mirror_rental_unit_address()")
    op.execute("ALTER TABLE rental_units DROP COLUMN normalized_address")


def downgrade() -> None:
    """Restore the legacy key exactly while both versions share normalization."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE rental_units ADD COLUMN normalized_address text")
    op.execute("UPDATE rental_units SET normalized_address = canonical_address")
    op.execute(
        """
        ALTER TABLE rental_units
            ALTER COLUMN normalized_address SET NOT NULL,
            ADD CONSTRAINT rental_units_address_unique UNIQUE (landlord_id, normalized_address)
        """
    )
    op.execute("ALTER TABLE rental_units ALTER COLUMN canonical_address DROP NOT NULL")
    op.execute(
        """
        CREATE FUNCTION mirror_rental_unit_address() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.canonical_address IS NULL THEN
                    NEW.canonical_address := NEW.normalized_address;
                ELSIF NEW.normalized_address IS NULL THEN
                    NEW.normalized_address := NEW.canonical_address;
                END IF;
            ELSIF NEW.canonical_address IS NOT DISTINCT FROM OLD.canonical_address THEN
                NEW.canonical_address := NEW.normalized_address;
            ELSIF NEW.normalized_address IS NOT DISTINCT FROM OLD.normalized_address THEN
                NEW.normalized_address := NEW.canonical_address;
            END IF;
            IF NEW.canonical_address IS DISTINCT FROM NEW.normalized_address THEN
                RAISE EXCEPTION 'Conflicting rental unit address keys' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER rental_unit_address_bridge
        BEFORE INSERT OR UPDATE OF normalized_address, canonical_address ON rental_units
        FOR EACH ROW EXECUTE FUNCTION mirror_rental_unit_address()
        """
    )
