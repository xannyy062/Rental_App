"""Capture catalog cache events transactionally."""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE catalog_cache_outbox (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            event_type text NOT NULL CHECK (event_type IN (
                'ListingRevised', 'ListingApproved', 'ListingHidden', 'ListingRestored'
            )),
            listing_id uuid NOT NULL,
            affected_version_ids uuid[] NOT NULL CHECK (
                cardinality(affected_version_ids) BETWEEN 1 AND 100
                AND array_position(affected_version_ids, NULL) IS NULL
            ),
            occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            published_at timestamptz,
            next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            lease_token uuid,
            lease_until timestamptz,
            CHECK ((lease_token IS NULL) = (lease_until IS NULL))
        )
        """)
    op.execute("""
        CREATE INDEX catalog_cache_outbox_due ON catalog_cache_outbox (next_attempt_at, id)
        WHERE published_at IS NULL
        """)
    op.execute("""
        CREATE FUNCTION capture_catalog_cache_version() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            kind text;
            prior uuid;
            prior_approved uuid;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.version_number = 1 THEN
                    RETURN NEW;
                END IF;
                kind := 'ListingRevised';
            ELSIF NEW.moderation_status = 'APPROVED'
                    AND OLD.moderation_status IS DISTINCT FROM NEW.moderation_status THEN
                kind := 'ListingApproved';
            ELSE
                RETURN NEW;
            END IF;
            SELECT id INTO prior FROM listing_versions
            WHERE listing_id = NEW.listing_id AND version_number < NEW.version_number
            ORDER BY version_number DESC LIMIT 1;
            SELECT id INTO prior_approved FROM listing_versions
            WHERE listing_id = NEW.listing_id AND version_number < NEW.version_number
              AND moderation_status = 'APPROVED'
            ORDER BY version_number DESC LIMIT 1;
            INSERT INTO catalog_cache_outbox(event_type, listing_id, affected_version_ids)
            VALUES (kind, NEW.listing_id, array_remove(ARRAY[
                CASE WHEN prior_approved IS DISTINCT FROM prior THEN prior_approved END,
                prior, NEW.id
            ], NULL));
            RETURN NEW;
        END;
        $$
        """)
    op.execute("""
        CREATE TRIGGER catalog_cache_version_event
        AFTER INSERT OR UPDATE OF moderation_status ON listing_versions
        FOR EACH ROW EXECUTE FUNCTION capture_catalog_cache_version()
        """)
    op.execute("""
        CREATE FUNCTION capture_catalog_cache_visibility() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            target uuid;
            current_version uuid;
            approved_version uuid;
            kind text;
        BEGIN
            IF TG_TABLE_NAME = 'listings' THEN
                target := NEW.id;
                kind := 'ListingHidden';
            ELSE
                target := NEW.listing_id;
                kind := CASE NEW.outcome
                    WHEN 'RESTORE' THEN 'ListingRestored'
                    WHEN 'HIDE' THEN 'ListingHidden'
                    WHEN 'MODERATOR_HIDE' THEN 'ListingHidden'
                    ELSE NULL
                END;
            END IF;
            IF kind IS NULL THEN
                RETURN NEW;
            END IF;
            SELECT id INTO current_version FROM listing_versions
            WHERE listing_id = target ORDER BY version_number DESC LIMIT 1;
            SELECT id INTO approved_version FROM listing_versions
            WHERE listing_id = target AND moderation_status = 'APPROVED'
            ORDER BY version_number DESC LIMIT 1;
            IF current_version IS NOT NULL THEN
                INSERT INTO catalog_cache_outbox(event_type, listing_id, affected_version_ids)
                VALUES (kind, target, array_remove(ARRAY[
                    CASE WHEN approved_version IS DISTINCT FROM current_version
                         THEN approved_version END, current_version
                ], NULL));
            END IF;
            RETURN NEW;
        END;
        $$
        """)
    op.execute("""
        CREATE TRIGGER catalog_cache_visibility_event
        AFTER INSERT ON listing_visibility_decisions
        FOR EACH ROW EXECUTE FUNCTION capture_catalog_cache_visibility()
        """)
    op.execute("""
        CREATE TRIGGER catalog_cache_account_hide_event
        AFTER UPDATE OF account_hidden ON listings
        FOR EACH ROW
        WHEN (OLD.visibility = 'PUBLISHED' AND NOT OLD.account_hidden AND NEW.account_hidden)
        EXECUTE FUNCTION capture_catalog_cache_visibility()
        """)


def downgrade() -> None:
    op.execute("DROP TRIGGER catalog_cache_account_hide_event ON listings")
    op.execute("DROP TRIGGER catalog_cache_visibility_event ON listing_visibility_decisions")
    op.execute("DROP FUNCTION capture_catalog_cache_visibility()")
    op.execute("DROP TRIGGER catalog_cache_version_event ON listing_versions")
    op.execute("DROP FUNCTION capture_catalog_cache_version()")
    op.execute("DROP TABLE catalog_cache_outbox")
