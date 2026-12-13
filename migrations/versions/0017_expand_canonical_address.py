"""Add the canonical address shadow without requiring new readers/writers.

Revision ID: 0017
Revises: 0016
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE rental_units ADD COLUMN canonical_address text,
            ADD COLUMN building_part text CHECK (
                building_part IS NULL OR length(btrim(building_part)) BETWEEN 1 AND 30
            )
        """
    )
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


def downgrade() -> None:
    op.execute("DROP TRIGGER rental_unit_address_bridge ON rental_units")
    op.execute("DROP FUNCTION mirror_rental_unit_address()")
    op.execute("ALTER TABLE rental_units DROP COLUMN canonical_address, DROP COLUMN building_part")
