"""Attach accepted temporary uploads and directory entries to versions.

Revision ID: 0010
Revises: 0009
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE photo_uploads ADD COLUMN bound_listing_id uuid
            REFERENCES listings(id) ON DELETE RESTRICT
        """
    )
    op.execute(
        """
        CREATE TABLE listing_photos (
            listing_version_id uuid NOT NULL REFERENCES listing_versions(id) ON DELETE RESTRICT,
            photo_id uuid NOT NULL REFERENCES photo_uploads(id) ON DELETE RESTRICT,
            position integer NOT NULL CHECK (position BETWEEN 0 AND 9),
            PRIMARY KEY (listing_version_id, photo_id),
            UNIQUE (listing_version_id, position)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE listing_amenities (
            listing_version_id uuid NOT NULL REFERENCES listing_versions(id) ON DELETE RESTRICT,
            amenity_id uuid NOT NULL REFERENCES amenities(id) ON DELETE RESTRICT,
            PRIMARY KEY (listing_version_id, amenity_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE listing_amenities")
    op.execute("DROP TABLE listing_photos")
    op.execute("ALTER TABLE photo_uploads DROP COLUMN bound_listing_id")
