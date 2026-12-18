"""Public account reviews and authenticated review publication."""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from asyncpg import InterfaceError, PostgresError, Record
from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from rental_app.accounts.api import read_account
from rental_app.accounts.reviews_postgres import (
    BookingNotCompletedError,
    DuplicateReviewError,
    ReviewBookingNotFoundError,
    ReviewForbiddenError,
    ReviewsPostgres,
)
from rental_app.accounts.service import AccountService
from rental_app.api.cursors import Cursors
from rental_app.api.problems import ApiProblemError
from rental_app.bookings.v1_booking import Connections
from rental_app.catalog.postgres import CatalogPostgres

type Rating = Annotated[int, Field(ge=1, le=5, strict=True)]
type ReviewBody = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]


class CreateReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: Rating
    body: ReviewBody | None = None


class PublicReview(BaseModel):
    id: UUID
    rating: Rating
    body: ReviewBody | None
    created_at: datetime


class PublicReviewsPage(BaseModel):
    items: list[PublicReview]
    next_cursor: str | None
    average_rating: float | None
    review_count: int


def public_review(row: Record) -> PublicReview:
    return PublicReview(
        id=row["id"], rating=row["rating"], body=row["body"], created_at=row["created_at"]
    )


def create_review_router(
    get_account_service: Callable[[], AccountService], connections: Connections, secret: str
) -> APIRouter:
    router = APIRouter(prefix="/v1")
    cursors = Cursors(secret)

    @router.post("/bookings/{id}/reviews", status_code=201, tags=["bookings"])
    async def publish_review(
        request: Request, response: Response, id: UUID, body: CreateReview
    ) -> PublicReview:
        actor = await read_account(request, get_account_service())
        if actor.status != "ACTIVE":
            raise ApiProblemError("forbidden")
        try:
            async with connections() as connection:
                recipient, row = await ReviewsPostgres(connection).publish(
                    id, actor.id, body.rating, body.body
                )
        except ReviewForbiddenError as exc:
            raise ApiProblemError("forbidden") from exc
        except ReviewBookingNotFoundError as exc:
            raise ApiProblemError("not-found") from exc
        except BookingNotCompletedError as exc:
            raise ApiProblemError("review-booking-state") from exc
        except DuplicateReviewError as exc:
            raise ApiProblemError("review-exists") from exc
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        review = public_review(row)
        response.headers["Location"] = f"/v1/accounts/{recipient}/reviews/{review.id}"
        return review

    @router.get("/listings/{id}/reviews", tags=["catalog"])
    async def listing_reviews(
        id: UUID,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
    ) -> PublicReviewsPage:
        try:
            async with connections() as connection:
                row = await CatalogPostgres(connection).public(id)
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if row is None:
            raise ApiProblemError("not-found")
        return await list_reviews(row["landlord_id"], limit, cursor)

    @router.get("/accounts/{id}/reviews", tags=["accounts"])
    async def list_reviews(
        id: UUID,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
    ) -> PublicReviewsPage:
        scope = f"profile-reviews:{id}"
        cursor_values = None if cursor is None else cursors.read(scope, cursor)
        try:
            async with connections() as connection:
                result = await ReviewsPostgres(connection).list_received(
                    id, cursor_values, limit + 1
                )
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if result is None:
            raise ApiProblemError("not-found")
        total, average, rows = result
        page = [public_review(row) for row in rows[:limit]]
        following = (
            cursors.issue(scope, page[-1].created_at, page[-1].id) if len(rows) > limit else None
        )
        return PublicReviewsPage(
            items=page, next_cursor=following, average_rating=average, review_count=total
        )

    @router.get("/accounts/{id}/reviews/{review_id}", tags=["accounts"])
    async def get_review(id: UUID, review_id: UUID) -> PublicReview:
        try:
            async with connections() as connection:
                row = await ReviewsPostgres(connection).find_received(id, review_id)
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if row is None:
            raise ApiProblemError("not-found")
        return public_review(row)

    return router
