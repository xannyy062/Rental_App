"""Owner listing inventory, visibility, and the public amenities directory."""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from asyncpg import InterfaceError, PostgresError, Record
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, StringConstraints

from rental_app.accounts.api import read_account
from rental_app.accounts.service import AccountService
from rental_app.api.cursors import Cursors
from rental_app.api.problems import ApiProblemError
from rental_app.api.v1_catalog import Cursor, DecisionDetails, Limit
from rental_app.bookings.v1_booking import Connections
from rental_app.catalog.owner_postgres import (
    ListingNotOwnedError,
    OwnerUnavailableError,
    PostgresOwnerListings,
)
from rental_app.catalog.policy import VisibilityConflictError


class Amenity(BaseModel):
    id: UUID
    code: str
    name: str


class Amenities(BaseModel):
    items: list[Amenity]


class OwnedListing(BaseModel):
    id: UUID
    cover_id: UUID | None
    visibility: str
    created_at: datetime
    version_id: UUID
    version_number: int
    moderation_status: str
    address: str


class OwnerListings(BaseModel):
    items: list[OwnedListing]
    next_cursor: str | None


class OwnedVersion(BaseModel):
    id: UUID
    version_number: int
    moderation_status: str
    created_at: datetime
    decision: DecisionDetails | None


class OwnerVersions(BaseModel):
    items: list[OwnedVersion]
    next_cursor: str | None


class VisibilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["hide", "restore"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class ListingVisibility(BaseModel):
    id: UUID
    visibility: str


def to_version(row: Record) -> OwnedVersion:
    decision_id = row["decision_id"]
    return OwnedVersion(
        id=row["id"],
        version_number=row["version_number"],
        moderation_status=row["moderation_status"],
        created_at=row["created_at"],
        decision=(
            None
            if decision_id is None
            else DecisionDetails(
                id=decision_id,
                outcome=row["outcome"],
                reason=row["reason"],
                created_at=row["decided_at"],
            )
        ),
    )


def create_owner_listings_router(
    get_account_service: Callable[[], AccountService], connections: Connections, secret: str
) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["catalog"])
    cursors = Cursors(secret)

    async def active_owner(request: Request) -> UUID:
        actor = await read_account(request, get_account_service())
        if actor.status != "ACTIVE":
            raise ApiProblemError("forbidden")
        return actor.id

    @router.get("/amenities")
    async def amenities() -> Amenities:
        try:
            async with connections() as connection:
                rows = await PostgresOwnerListings(connection).amenities()
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        return Amenities(items=[Amenity.model_validate(dict(row)) for row in rows])

    @router.get("/accounts/me/listings")
    async def listings(
        request: Request, limit: Limit = 20, cursor: Cursor = None, listing_id: UUID | None = None
    ) -> OwnerListings:
        owner = await active_owner(request)
        scope = f"owner-listings:{owner}"
        if listing_id is not None:
            scope += f":{listing_id}"
        position = None if cursor is None else cursors.read(scope, cursor)
        try:
            async with connections() as connection:
                rows = await PostgresOwnerListings(connection).listings(
                    owner, position, limit + 1, listing_id
                )
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        items = [OwnedListing.model_validate(dict(row)) for row in rows[:limit]]
        following = (
            cursors.issue(scope, items[-1].created_at, items[-1].id) if len(rows) > limit else None
        )
        return OwnerListings(items=items, next_cursor=following)

    @router.get("/accounts/me/listings/{id}/versions")
    async def versions(
        id: UUID, request: Request, limit: Limit = 20, cursor: Cursor = None
    ) -> OwnerVersions:
        owner = await active_owner(request)
        scope = f"owner-versions:{owner}:{id}"
        position = None if cursor is None else cursors.read(scope, cursor)
        try:
            async with (
                connections() as connection,
                connection.transaction(isolation="repeatable_read", readonly=True),
            ):
                rows = await PostgresOwnerListings(connection).versions(
                    owner, id, position, limit + 1
                )
        except ListingNotOwnedError:
            raise ApiProblemError("not-found") from None
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        items = [to_version(row) for row in rows[:limit]]
        following = (
            cursors.issue(scope, items[-1].created_at, items[-1].id) if len(rows) > limit else None
        )
        return OwnerVersions(items=items, next_cursor=following)

    @router.post("/listings/{id}/visibility")
    async def visibility(id: UUID, request: Request, data: VisibilityRequest) -> ListingVisibility:
        owner = await active_owner(request)
        try:
            async with connections() as connection:
                result = await PostgresOwnerListings(connection).visibility(
                    owner, id, data.action, data.reason or None
                )
        except OwnerUnavailableError:
            raise ApiProblemError("forbidden") from None
        except ListingNotOwnedError:
            raise ApiProblemError("not-found") from None
        except VisibilityConflictError:
            raise ApiProblemError("listing-state") from None
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        return ListingVisibility(id=id, visibility=result)

    return router
