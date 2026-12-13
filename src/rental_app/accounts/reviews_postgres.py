"""Persistence for reviews and their public rating projection."""

from datetime import datetime
from uuid import UUID, uuid4

from asyncpg import Connection, Record


class ReviewForbiddenError(ValueError):
    """The author cannot publish reviews."""


class ReviewBookingNotFoundError(ValueError):
    """The booking is missing or does not belong to the author."""


class BookingNotCompletedError(ValueError):
    """Reviews require a completed booking."""


class DuplicateReviewError(ValueError):
    """The author already reviewed their counterpart in this booking."""


class ReviewsPostgres:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def publish(
        self, booking_id: UUID, author_id: UUID, rating: int, body: str | None
    ) -> tuple[UUID, Record]:
        async with self.connection.transaction():
            status = await self.connection.fetchval(
                "SELECT status FROM accounts WHERE id = $1 FOR SHARE", author_id
            )
            if status != "ACTIVE":
                raise ReviewForbiddenError
            booking = await self.connection.fetchrow(
                """
                SELECT status, CASE WHEN tenant_id = $2 THEN landlord_id ELSE tenant_id END
                    AS recipient_id
                FROM bookings WHERE id = $1 AND ($2 = tenant_id OR $2 = landlord_id)
                FOR SHARE
                """,
                booking_id,
                author_id,
            )
            if booking is None:
                raise ReviewBookingNotFoundError
            if booking["status"] != "COMPLETED":
                raise BookingNotCompletedError
            recipient_id: UUID = booking["recipient_id"]
            review = await self.connection.fetchrow(
                """
                INSERT INTO reviews (id, booking_id, author_id, recipient_id, rating, body)
                VALUES ($1, $2, $3, $4, $5, $6)
                ON CONFLICT ON CONSTRAINT reviews_one_per_side DO NOTHING
                RETURNING id, rating, body, created_at
                """,
                uuid4(),
                booking_id,
                author_id,
                recipient_id,
                rating,
                body,
            )
            if review is None:
                raise DuplicateReviewError
            return recipient_id, review

    async def list_received(
        self, recipient_id: UUID, cursor: tuple[datetime, UUID] | None, limit: int
    ) -> tuple[int, float | None, list[Record]] | None:
        async with self.connection.transaction(isolation="repeatable_read", readonly=True):
            exists = await self.connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM accounts WHERE id = $1)", recipient_id
            )
            if not exists:
                return None
            summary = await self.connection.fetchrow(
                """
                SELECT count(*) AS review_count, round(avg(rating), 2)::float8 AS average_rating
                FROM reviews WHERE recipient_id = $1
                """,
                recipient_id,
            )
            assert summary is not None
            timestamp, review_id = cursor if cursor is not None else (None, None)
            rows = await self.connection.fetch(
                """
                SELECT id, rating, body, created_at FROM reviews
                WHERE recipient_id = $1 AND ($2::timestamptz IS NULL OR (created_at, id) < ($2, $3))
                ORDER BY created_at DESC, id DESC LIMIT $4
                """,
                recipient_id,
                timestamp,
                review_id,
                limit,
            )
            return summary["review_count"], summary["average_rating"], rows

    async def find_received(self, recipient_id: UUID, review_id: UUID) -> Record | None:
        return await self.connection.fetchrow(
            """
            SELECT id, rating, body, created_at FROM reviews WHERE recipient_id = $1 AND id = $2
            """,
            recipient_id,
            review_id,
        )
