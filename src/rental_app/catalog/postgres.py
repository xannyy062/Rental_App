"""SQL projections and write operations for catalog and moderation."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from asyncpg import Connection, Record

from rental_app.catalog.policy import ModeratorRequiredError, ReviewState

CURRENT_LISTING = """
    SELECT l.id, l.created_at, l.availability_unit_id, v.id AS version_id, l.landlord_id,
           v.public_address, v.district, v.rooms, v.description, v.rules, v.latitude, v.longitude
    FROM listings AS l JOIN accounts AS owner ON owner.id = l.landlord_id
    JOIN LATERAL (
        SELECT current.* FROM listing_versions AS current
        WHERE current.listing_id = l.id ORDER BY current.version_number DESC LIMIT 1
    ) AS v ON TRUE
    WHERE l.visibility = 'PUBLISHED' AND NOT l.moderator_hidden AND NOT l.account_hidden
        AND owner.status = 'ACTIVE' AND v.moderation_status = 'APPROVED'
"""
PUBLIC_TARIFFS = """
    SELECT jsonb_agg(
        jsonb_build_object('type', rental_type, 'rate', rate::text, 'currency', currency)
        ORDER BY rental_type
    )
    FROM rental_tariffs WHERE listing_version_id = current.version_id
"""
PUBLIC_CATALOG_FILTER = """
    WHERE ($1::text IS NULL OR lower(district) = lower($1))
        AND ($2::integer IS NULL OR rooms = $2)
        AND EXISTS (
            SELECT FROM rental_tariffs AS t WHERE t.listing_version_id = current.version_id
                AND ($3::text IS NULL OR t.rental_type = $3)
                AND ($4::numeric IS NULL OR t.rate >= $4)
                AND ($5::numeric IS NULL OR t.rate <= $5)
        )
        AND ($6::date IS NULL OR (
            EXISTS (
                SELECT FROM available_periods AS windows
                WHERE windows.listing_version_id = current.version_id
                    AND daterange(windows.start_date, windows.end_date, '[)')
                        @> daterange($6,$7,'[)')
            )
            AND NOT EXISTS (
                SELECT FROM blocked_periods AS blocked
                WHERE blocked.availability_unit_id = current.availability_unit_id AND blocked.active
                    AND blocked.period && daterange($6,$7,'[)')
            )
        ))
        AND (cardinality($10::text[]) = 0 OR (
            SELECT count(*)
            FROM listing_amenities AS la JOIN amenities AS a ON a.id = la.amenity_id
            WHERE la.listing_version_id = current.version_id AND a.code = ANY($10)
        ) = cardinality($10))
        AND ($11::numeric IS NULL OR (
            SELECT round(avg(r.rating), 2) FROM reviews AS r
            WHERE r.recipient_id = current.landlord_id
        ) >= $11)
        AND ($8::timestamptz IS NULL OR (created_at, id) < ($8, $9))
    ORDER BY created_at DESC, id DESC LIMIT $12
"""
PUBLIC_PHOTOS = """
    ARRAY(SELECT photo_id FROM listing_photos WHERE listing_version_id = current.version_id
          ORDER BY position) AS photo_ids
"""
# Same PostgreSQL eligibility and cursor; only the immutable projection is deferred.
PUBLIC_CANDIDATES = f"""
    WITH current AS ({CURRENT_LISTING}) SELECT current.*, {PUBLIC_PHOTOS} FROM current
    {PUBLIC_CATALOG_FILTER}
"""
PUBLIC_CATALOG = f"""
    WITH current AS ({CURRENT_LISTING})
    SELECT current.*, {PUBLIC_PHOTOS}, ({PUBLIC_TARIFFS}) AS tariffs FROM current
    {PUBLIC_CATALOG_FILTER}
"""
VERSION_TARIFFS = """
    SELECT listing_version_id,
           jsonb_agg(
               jsonb_build_object('type', rental_type, 'rate', rate::text, 'currency', currency)
               ORDER BY rental_type
           ) AS tariffs
    FROM rental_tariffs WHERE listing_version_id = ANY($1::uuid[])
    GROUP BY listing_version_id
"""
PUBLIC_DETAILS = f"""
    WITH current AS ({CURRENT_LISTING})
    SELECT current.*, ({PUBLIC_TARIFFS}) AS tariffs,
        {PUBLIC_PHOTOS},
        ARRAY(SELECT a.code FROM listing_amenities AS la JOIN amenities AS a ON a.id = la.amenity_id
              WHERE la.listing_version_id = current.version_id ORDER BY a.code) AS amenity_codes
    FROM current WHERE current.id = $1
"""
GEO_MATCHES = f"""
    WITH current AS ({CURRENT_LISTING})
    SELECT DISTINCT public_address, latitude, longitude FROM current
    WHERE latitude IS NOT NULL AND longitude IS NOT NULL
      AND position(lower($1::text) IN lower(public_address)) > 0
    ORDER BY public_address, latitude, longitude LIMIT $2
"""
PUBLIC_PHOTO = f"""
    WITH current AS ({CURRENT_LISTING})
    SELECT p.normalized_jpeg FROM current
    JOIN listing_photos AS lp ON lp.listing_version_id = current.version_id
    JOIN photo_uploads AS p ON p.id = lp.photo_id
    WHERE current.id = $1 AND p.id = $2
"""
FREE_WINDOWS = f"""
    WITH current AS ({CURRENT_LISTING})
    SELECT range_start, range_end FROM (
        SELECT DISTINCT lower(interval.period) AS range_start, upper(interval.period) AS range_end
        FROM current JOIN available_periods AS a ON a.listing_version_id = current.version_id
        CROSS JOIN LATERAL unnest(
            (
                datemultirange(daterange(a.start_date, a.end_date, '[)'))
                    * datemultirange(daterange($2,$3,'[)'))
            ) - coalesce(
                (SELECT range_agg(b.period) FROM blocked_periods AS b
                 WHERE b.availability_unit_id = current.availability_unit_id AND b.active),
                '{{}}'::datemultirange
            )
        ) AS interval(period)
        WHERE current.id = $1
    ) AS windows ORDER BY range_start, range_end
"""
QUEUE = """
    SELECT v.id, v.listing_id, v.district, v.description, v.created_at,
           ARRAY(SELECT photo_id FROM listing_photos WHERE listing_version_id = v.id
                 ORDER BY position) AS photo_ids,
           EXISTS (
               SELECT FROM rental_units AS other
               WHERE other.landlord_id <> r.landlord_id
                 AND other.canonical_address = r.canonical_address
           ) AS possible_duplicate
    FROM listing_versions AS v JOIN listings AS l ON l.id = v.listing_id
    JOIN rental_units AS r ON r.id = l.availability_unit_id
    WHERE v.moderation_status = 'PENDING_REVIEW' AND l.landlord_id <> $4
        AND v.version_number = (
            SELECT max(n.version_number) FROM listing_versions n WHERE n.listing_id = l.id
        )
        AND ($1::timestamptz IS NULL OR (v.created_at, v.id) < ($1, $2))
    ORDER BY v.created_at DESC, v.id DESC LIMIT $3
"""
CHECK_MODERATOR = "SELECT status, is_moderator FROM accounts WHERE id = $1 FOR SHARE"
TARGET = """
    SELECT v.moderation_status, l.landlord_id, l.moderator_hidden, l.account_hidden,
           owner.status AS owner_status,
           v.version_number = (
               SELECT max(n.version_number) FROM listing_versions n WHERE n.listing_id = l.id
           ) AS latest
    FROM listings AS l JOIN listing_versions AS v ON v.listing_id = l.id
    JOIN accounts AS owner ON owner.id = l.landlord_id
    WHERE l.id = $1 AND v.id = $2 FOR UPDATE OF l, v FOR SHARE OF owner
"""
SAVE_DECISION = """
    INSERT INTO moderation_decisions (id, listing_version_id, moderator_id, outcome, reason)
    VALUES ($1,$2,$3,$4,$5)
    RETURNING id, outcome, reason, created_at
"""
MARK_VERSION = "UPDATE listing_versions SET moderation_status = $2 WHERE id = $1"
MARK_VISIBILITY = """
    UPDATE listings SET visibility = $2,
                        hidden_at = CASE WHEN $2 = 'PUBLISHED' THEN NULL ELSE now() END
    WHERE id = $1
"""
FIND_DECISION = """
    SELECT d.id, d.outcome, d.reason, d.created_at
    FROM moderation_decisions AS d
    JOIN listing_versions AS v ON v.id = d.listing_version_id
    JOIN listings AS l ON l.id = v.listing_id
    JOIN accounts AS actor ON actor.id = $4
    WHERE l.id = $1 AND v.id = $2 AND d.id = $3
        AND (l.landlord_id = actor.id OR (actor.status = 'ACTIVE' AND actor.is_moderator))
"""


@dataclass(frozen=True)
class Search:
    district: str | None
    rooms: int | None
    rental_type: str | None
    minimum_rate: Decimal | None
    maximum_rate: Decimal | None
    start: date | None
    end: date | None
    amenity_codes: tuple[str, ...]
    minimum_rating: Decimal | None


class MissingListingVersionError(ValueError):
    """The listing version does not exist in this listing."""


class CatalogPostgres:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def find(
        self,
        search: Search,
        cursor: tuple[datetime, UUID] | None,
        limit: int,
        *,
        include_tariffs: bool = True,
    ) -> list[Record]:
        stamp, identifier = (None, None) if cursor is None else cursor
        return await self.connection.fetch(
            PUBLIC_CATALOG if include_tariffs else PUBLIC_CANDIDATES,
            search.district,
            search.rooms,
            search.rental_type,
            search.minimum_rate,
            search.maximum_rate,
            search.start,
            search.end,
            stamp,
            identifier,
            search.amenity_codes,
            search.minimum_rating,
            limit,
        )

    async def version_tariffs(self, versions: list[UUID]) -> dict[UUID, str]:
        rows = await self.connection.fetch(VERSION_TARIFFS, versions)
        return {row["listing_version_id"]: row["tariffs"] for row in rows}

    async def public(self, identifier: UUID) -> Record | None:
        return await self.connection.fetchrow(PUBLIC_DETAILS, identifier)

    async def preview(self, identifier: UUID) -> Record | None:
        return await self.connection.fetchrow(
            f"""
            WITH current AS ({CURRENT_LISTING})
            SELECT id, public_address AS address, {PUBLIC_PHOTOS} FROM current WHERE id = $1
            """,
            identifier,
        )

    async def geocoding(self, query: str, limit: int) -> list[Record]:
        return await self.connection.fetch(GEO_MATCHES, query, limit)

    async def public_photo(self, identifier: UUID, photo: UUID) -> bytes | None:
        data = await self.connection.fetchval(PUBLIC_PHOTO, identifier, photo)
        return None if data is None else bytes(data)

    async def free(self, identifier: UUID, start: date, end: date) -> list[Record]:
        return await self.connection.fetch(FREE_WINDOWS, identifier, start, end)

    async def pending(
        self, actor: UUID, cursor: tuple[datetime, UUID] | None, limit: int
    ) -> list[Record]:
        stamp, identifier = (None, None) if cursor is None else cursor
        return await self.connection.fetch(QUEUE, stamp, identifier, limit, actor)

    async def decide(
        self, listing: UUID, version: UUID, actor: UUID, outcome: str, reason: str | None
    ) -> Record:
        async with self.connection.transaction():
            moderator = await self.connection.fetchrow(CHECK_MODERATOR, actor)
            if (
                moderator is None
                or moderator["status"] != "ACTIVE"
                or not moderator["is_moderator"]
            ):
                raise ModeratorRequiredError
            target = await self.connection.fetchrow(TARGET, listing, version)
            if target is None:
                raise MissingListingVersionError
            if target["landlord_id"] == actor:
                raise ModeratorRequiredError
            visibility = ReviewState(
                str(target["moderation_status"]),
                bool(target["latest"]),
                target["owner_status"] == "ACTIVE",
                bool(target["account_hidden"]),
                bool(target["moderator_hidden"]),
            ).visibility_after(outcome)
            decision = await self.connection.fetchrow(
                SAVE_DECISION, uuid4(), version, actor, outcome, reason
            )
            await self.connection.execute(MARK_VERSION, version, outcome)
            await self.connection.execute(MARK_VISIBILITY, listing, visibility)
        if decision is None:
            raise RuntimeError("The moderation decision was not returned")
        return decision

    async def decision(
        self, listing: UUID, version: UUID, decision: UUID, actor: UUID
    ) -> Record | None:
        return await self.connection.fetchrow(FIND_DECISION, listing, version, decision, actor)
