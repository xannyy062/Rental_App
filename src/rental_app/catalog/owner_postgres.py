"""Repository for the authenticated owner's inventory and visibility."""

from datetime import datetime
from uuid import UUID, uuid4

from asyncpg import Connection, Record

from rental_app.catalog.policy import VisibilityState

AMENITIES = "SELECT id, code, name FROM amenities ORDER BY code"
OWNED_LISTINGS = """
    SELECT l.id,l.visibility,l.created_at,v.id AS version_id,v.version_number,
           v.moderation_status,v.public_address AS address,
           (SELECT photo_id FROM listing_photos WHERE listing_version_id = v.id
            ORDER BY position LIMIT 1) AS cover_id
    FROM listings AS l JOIN LATERAL (
        SELECT v.* FROM listing_versions AS v WHERE v.listing_id = l.id
        ORDER BY v.version_number DESC LIMIT 1
    ) AS v ON TRUE
    WHERE l.landlord_id = $1 AND ($2::timestamptz IS NULL OR (l.created_at,l.id) < ($2,$3))
        AND ($5::uuid IS NULL OR l.id = $5)
    ORDER BY l.created_at DESC,l.id DESC LIMIT $4
"""
OWNS_LISTING = "SELECT id FROM listings WHERE landlord_id = $1 AND id = $2"
OWNED_VERSIONS = """
    SELECT v.id,v.version_number,v.moderation_status,v.created_at,
           d.id AS decision_id,d.outcome,d.reason,d.created_at AS decided_at
    FROM listing_versions AS v JOIN listings AS l ON l.id = v.listing_id
    LEFT JOIN moderation_decisions AS d ON d.listing_version_id = v.id
    WHERE l.landlord_id = $1 AND l.id = $2
        AND ($3::timestamptz IS NULL OR (v.created_at,v.id) < ($3,$4))
    ORDER BY v.created_at DESC,v.id DESC LIMIT $5
"""
CHECK_OWNER = "SELECT status FROM accounts WHERE id = $1 FOR SHARE"
LOCK_OWNER_LISTING = """
    SELECT l.visibility,l.account_hidden,l.moderator_hidden,
           (
               SELECT v.moderation_status FROM listing_versions AS v
               WHERE v.listing_id = l.id ORDER BY v.version_number DESC LIMIT 1
           ) AS moderation_status
    FROM listings AS l WHERE l.landlord_id = $1 AND l.id = $2 FOR UPDATE OF l
"""
UPDATE_VISIBILITY = """
    UPDATE listings SET visibility = $2,
                        hidden_at = CASE WHEN $2 = 'HIDDEN' THEN now() END,
                        hide_reason = CASE WHEN $2 = 'HIDDEN' THEN coalesce($3,hide_reason) END
    WHERE id = $1
"""
SAVE_VISIBILITY_DECISION = """
    INSERT INTO listing_visibility_decisions (id,listing_id,actor_id,outcome,reason)
    VALUES ($1,$2,$3,$4,$5)
"""


class ListingNotOwnedError(ValueError):
    """The listing is absent or not owned by the actor."""


class OwnerUnavailableError(ValueError):
    """The listing owner is not an active account."""


class PostgresOwnerListings:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def amenities(self) -> list[Record]:
        return await self.connection.fetch(AMENITIES)

    async def listings(
        self, owner: UUID, cursor: tuple[datetime, UUID] | None, limit: int, listing: UUID | None
    ) -> list[Record]:
        stamp, identifier = (None, None) if cursor is None else cursor
        return await self.connection.fetch(OWNED_LISTINGS, owner, stamp, identifier, limit, listing)

    async def versions(
        self, owner: UUID, listing: UUID, cursor: tuple[datetime, UUID] | None, limit: int
    ) -> list[Record]:
        if not await self.connection.fetchval(OWNS_LISTING, owner, listing):
            raise ListingNotOwnedError
        stamp, identifier = (None, None) if cursor is None else cursor
        return await self.connection.fetch(OWNED_VERSIONS, owner, listing, stamp, identifier, limit)

    async def visibility(self, owner: UUID, listing: UUID, action: str, reason: str | None) -> str:
        async with self.connection.transaction():
            if await self.connection.fetchval(CHECK_OWNER, owner) != "ACTIVE":
                raise OwnerUnavailableError
            row = await self.connection.fetchrow(LOCK_OWNER_LISTING, owner, listing)
            if row is None:
                raise ListingNotOwnedError
            state = VisibilityState(
                str(row["moderation_status"]),
                bool(row["account_hidden"]),
                bool(row["moderator_hidden"]),
            )
            requested = state.change(action)
            if requested != row["visibility"]:
                await self.connection.execute(UPDATE_VISIBILITY, listing, requested, reason)
                await self.connection.execute(
                    SAVE_VISIBILITY_DECISION, uuid4(), listing, owner, action.upper(), reason
                )
        return requested
