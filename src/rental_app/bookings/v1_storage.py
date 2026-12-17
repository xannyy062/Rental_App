"""PostgreSQL statements supporting versioned booking resources."""

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import cast
from uuid import UUID

from asyncpg import Connection, Record

from rental_app.bookings.domain.values import DateRange, RentalType
from rental_app.bookings.ports import ApprovedListing

CATALOG = """
    SELECT l.id, l.landlord_id, l.availability_unit_id, v.id AS version_id, v.rules
    FROM listings AS l JOIN accounts AS owner ON owner.id = l.landlord_id
    JOIN listing_versions AS v ON v.listing_id = l.id
    WHERE l.id = $1 AND l.visibility = 'PUBLISHED'
        AND NOT l.moderator_hidden AND NOT l.account_hidden AND owner.status = 'ACTIVE'
        AND v.moderation_status = 'APPROVED'
        AND v.version_number = (
            SELECT max(n.version_number) FROM listing_versions AS n WHERE n.listing_id = l.id
        )
    ORDER BY v.version_number DESC
    LIMIT 1 FOR SHARE OF l, owner, v
"""
TARIFFS = "SELECT rental_type, rate FROM rental_tariffs WHERE listing_version_id = $1 FOR SHARE"
WINDOWS = (
    "SELECT start_date, end_date FROM available_periods WHERE listing_version_id = $1 FOR SHARE"
)
ACTOR_LOCK = "SELECT status FROM accounts WHERE id = $1 FOR SHARE"
# A rare hash collision can delay another request, never read its record.
KEY_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))"
DELETE_EXPIRED_KEY = """
    DELETE FROM idempotency_keys
    WHERE account_id = $1 AND operation = 'booking.create' AND client_key = $2
        AND expires_at <= now()
"""
READ_KEY = """
    SELECT request_digest, response_body FROM idempotency_keys
    WHERE account_id = $1 AND operation = 'booking.create' AND client_key = $2
"""
SAVE_KEY = """
    INSERT INTO idempotency_keys (
        id, account_id, operation, client_key, request_digest, response_status,
        resource_id, response_body, expires_at
    )
    VALUES ($1, $2, 'booking.create', $3, $4, 201, $5, $6, now() + interval '1 day')
"""
DETAILS = """
    SELECT b.id, b.listing_id, b.status, b.start_date, b.end_date, b.created_at,
           b.total_price, b.currency, b.deadline_at, b.checkin_at, clock_timestamp() AS instant,
           CASE WHEN b.tenant_id = $2 THEN 'tenant' ELSE 'landlord' END AS role,
           b.rental_terms ->> 'rental_type' AS rental_type,
           b.rental_terms ->> 'terms' AS rental_rules,
           CASE WHEN b.confirmed_at IS NOT NULL THEN v.private_address END AS private_address
    FROM bookings AS b JOIN listing_versions AS v ON v.id = b.listing_version_id
    WHERE b.id = $1 AND ($2 = b.landlord_id OR $2 = b.tenant_id)
"""
LIST = """
    SELECT id, listing_id, status, start_date, end_date, created_at
    FROM bookings
    WHERE (($2::text IS DISTINCT FROM 'landlord' AND tenant_id = $1) OR
           ($2::text IS DISTINCT FROM 'tenant' AND landlord_id = $1))
        AND ($3::text IS NULL OR status = $3)
        AND ($4::timestamptz IS NULL OR (created_at, id) < ($4, $5))
    ORDER BY created_at DESC, id DESC
    LIMIT $6
"""


async def read_catalog(connection: Connection, listing_id: UUID) -> ApprovedListing | None:
    row = await connection.fetchrow(CATALOG, listing_id)
    if row is None:
        return None
    version = cast(UUID, row["version_id"])
    rates = await connection.fetch(TARIFFS, version)
    windows = await connection.fetch(WINDOWS, version)
    tariffs: Mapping[RentalType, Decimal] = {
        cast(RentalType, rate["rental_type"]): cast(Decimal, rate["rate"]) for rate in rates
    }
    return ApprovedListing(
        landlord_id=cast(UUID, row["landlord_id"]),
        availability_unit_id=cast(UUID, row["availability_unit_id"]),
        version_id=version,
        tariffs=tariffs,
        available_periods=tuple(DateRange(w["start_date"], w["end_date"]) for w in windows),
        terms=str(row["rules"]),
    )


class PostgresBookingQueries:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def find(self, booking_id: UUID, account_id: UUID) -> Record | None:
        return await self.connection.fetchrow(DETAILS, booking_id, account_id)

    async def list(
        self,
        account_id: UUID,
        role: str | None,
        status: str | None,
        cursor: tuple[datetime, UUID] | None,
        limit: int,
    ) -> list[Record]:
        stamp, booking_id = (None, None) if cursor is None else cursor
        return await self.connection.fetch(LIST, account_id, role, status, stamp, booking_id, limit)
