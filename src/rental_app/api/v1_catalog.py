"""Public catalog and authenticated moderation HTTP resources."""

import json
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from asyncpg import InterfaceError, PostgresError, Record
from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from rental_app.accounts.api import read_account
from rental_app.accounts.service import AccountService
from rental_app.api.cursors import Cursors
from rental_app.api.problems import ApiProblemError
from rental_app.bookings.domain.errors import InvalidTariffError
from rental_app.bookings.domain.pricing import calculate_price
from rental_app.bookings.domain.values import DateRange, Money, RentalType
from rental_app.bookings.v1_booking import Connections
from rental_app.catalog.policy import AlreadyDecidedError, ModeratorRequiredError
from rental_app.catalog.ports import CardVersion, PublicTariffCache
from rental_app.catalog.postgres import (
    CatalogPostgres,
    MissingListingVersionError,
    Search,
)

type Outcome = Literal["APPROVED", "REJECTED", "CHANGES_REQUESTED"]
type Limit = Annotated[int, Query(ge=1, le=100)]
type Cursor = Annotated[str | None, Query(min_length=1, max_length=256)]
type Rate = Annotated[str | None, Query(pattern=r"^[0-9]{1,12}\.[0-9]{2}$")]
type AmenityCode = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
type Amenities = Annotated[list[AmenityCode] | None, Query(min_length=1, max_length=20)]
type MinimumRating = Annotated[Decimal | None, Query(ge=1, le=5, decimal_places=2)]


class Tariff(BaseModel):
    type: RentalType
    rate: str
    currency: Literal["RUB"]


class PublicListing(BaseModel):
    id: UUID
    photo_ids: list[UUID]
    address: str
    district: str
    rooms: int
    description: str
    rules: str
    latitude: float | None
    longitude: float | None
    tariffs: list[Tariff]


class PublicListingDetails(PublicListing):
    amenity_codes: list[str]


class GeocodingCandidate(BaseModel):
    address: str
    latitude: float
    longitude: float


class GeocodingResults(BaseModel):
    items: list[GeocodingCandidate]


class CatalogPage(BaseModel):
    items: list[PublicListing]
    next_cursor: str | None


class AvailablePeriod(BaseModel):
    start_date: date
    end_date: date


class Availability(BaseModel):
    periods: list[AvailablePeriod]
    total_price: str | None = None


class Candidate(BaseModel):
    id: UUID
    listing_id: UUID
    district: str
    description: str
    possible_duplicate: bool
    photo_ids: list[UUID]
    created_at: datetime


class QueuePage(BaseModel):
    items: list[Candidate]
    next_cursor: str | None


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Outcome
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class DecisionReply(BaseModel):
    id: UUID
    outcome: Outcome
    created_at: datetime


class DecisionDetails(DecisionReply):
    reason: str | None


def public_listing(row: Record, tariffs: str | None) -> PublicListing:
    return PublicListing.model_validate(
        {
            "id": row["id"],
            "address": row["public_address"],
            "photo_ids": row["photo_ids"],
            "district": row["district"],
            "rooms": row["rooms"],
            "description": row["description"],
            "rules": row["rules"],
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "tariffs": json.loads(tariffs) if tariffs else [],
        }
    )


def validate_range(start: date | None, end: date | None) -> None:
    if (start is None) != (end is None) or (
        start is not None and end is not None and not 1 <= (end - start).days <= 366
    ):
        raise ApiProblemError(
            "validation", errors=[{"field": "query.end_date", "code": "invalid_period"}]
        )


def create_catalog_router(
    get_account_service: Callable[[], AccountService],
    connections: Connections,
    secret: str,
    tariff_cache: PublicTariffCache | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["catalog"])
    cursors = Cursors(secret)

    @router.get("/geocoding-results")
    async def geocoding(
        request: Request,
        query: Annotated[str, Query(min_length=3, max_length=120)],
        limit: Annotated[int, Query(ge=1, le=10)] = 5,
    ) -> GeocodingResults:
        actor = await read_account(request, get_account_service())
        if actor.status != "ACTIVE":
            raise ApiProblemError("forbidden")
        query = query.strip()
        if len(query) < 3:
            raise ApiProblemError("validation")
        try:
            async with connections() as connection:
                rows = await CatalogPostgres(connection).geocoding(query, limit)
        except (PostgresError, InterfaceError, OSError, TimeoutError):
            raise ApiProblemError("unavailable") from None
        return GeocodingResults(
            items=[
                GeocodingCandidate(
                    address=row["public_address"],
                    latitude=float(row["latitude"]),
                    longitude=float(row["longitude"]),
                )
                for row in rows
            ]
        )

    @router.get("/listings")
    async def find_listings(
        district: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
        rooms: Annotated[int | None, Query(ge=1, le=100)] = None,
        rental_type: RentalType | None = None,
        min_rate: Rate = None,
        max_rate: Rate = None,
        start_date: date | None = None,
        end_date: date | None = None,
        amenity: Amenities = None,
        min_rating: MinimumRating = None,
        limit: Limit = 20,
        cursor: Cursor = None,
    ) -> CatalogPage:
        validate_range(start_date, end_date)
        minimum = None if min_rate is None else Decimal(min_rate)
        maximum = None if max_rate is None else Decimal(max_rate)
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ApiProblemError(
                "validation", errors=[{"field": "query.max_rate", "code": "invalid_price_range"}]
            )
        search = Search(
            district=district,
            rooms=rooms,
            rental_type=rental_type,
            minimum_rate=minimum,
            maximum_rate=maximum,
            start=start_date,
            end=end_date,
            amenity_codes=tuple(sorted(set(amenity or ()))),
            minimum_rating=None if min_rating is None else min_rating.quantize(Decimal("0.01")),
        )
        scope = f"catalog:{search!r}"
        position = None if cursor is None else cursors.read(scope, cursor)
        try:
            async with connections() as connection:
                catalog = CatalogPostgres(connection)
                rows = await catalog.find(
                    search, position, limit + 1, include_tariffs=tariff_cache is None
                )
                page = rows[:limit]
                if tariff_cache is None:
                    items = [public_listing(row, row["tariffs"]) for row in page]
                else:
                    cards: list[CardVersion] = [(row["id"], row["version_id"]) for row in page]
                    cached = await tariff_cache.get_many(cards)
                    known = {} if cached is None else cached
                    missing = [card for card in cards if card not in known]
                    loaded = (
                        await catalog.version_tariffs([version for _, version in missing])
                        if missing
                        else {}
                    )
                    fresh = {card: loaded.get(card[1], "[]") for card in missing}
                    items = [
                        public_listing(row, known.get(card) or fresh[card])
                        for row, card in zip(page, cards, strict=True)
                    ]
                    if cached is not None:
                        await tariff_cache.put_many(fresh)
        except (PostgresError, InterfaceError, OSError, TimeoutError):
            raise ApiProblemError("unavailable") from None
        following = (
            cursors.issue(scope, page[-1]["created_at"], page[-1]["id"])
            if len(rows) > limit
            else None
        )
        return CatalogPage(items=items, next_cursor=following)

    @router.get("/listings/{id}")
    async def get_listing(id: UUID) -> PublicListingDetails:
        try:
            async with connections() as connection:
                row = await CatalogPostgres(connection).public(id)
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        if row is None:
            raise ApiProblemError("not-found")
        return PublicListingDetails(
            **public_listing(row, row["tariffs"]).model_dump(),
            amenity_codes=row["amenity_codes"],
        )

    @router.get("/listings/{id}/photos/{photo_id}")
    async def get_public_photo(id: UUID, photo_id: UUID) -> Response:
        try:
            async with connections() as connection:
                data = await CatalogPostgres(connection).public_photo(id, photo_id)
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if data is None:
            raise ApiProblemError("not-found")
        return Response(data, media_type="image/jpeg")

    @router.get("/listings/{id}/availability", response_model_exclude_none=True)
    async def get_availability(
        id: UUID, start_date: date, end_date: date, rental_type: RentalType | None = None
    ) -> Availability:
        validate_range(start_date, end_date)
        try:
            async with (
                connections() as connection,
                connection.transaction(isolation="repeatable_read", readonly=True),
            ):
                catalog = CatalogPostgres(connection)
                listing = await catalog.public(id)
                if listing is None:
                    raise ApiProblemError("not-found")
                periods = await catalog.free(id, start_date, end_date)
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        total = None
        if rental_type and any(
            r["range_start"] <= start_date and r["range_end"] >= end_date for r in periods
        ):
            for tariff in public_listing(listing, listing["tariffs"]).tariffs:
                if tariff.type == rental_type:
                    try:
                        price = calculate_price(
                            DateRange(start_date, end_date),
                            rental_type,
                            Money(Decimal(tariff.rate)),
                        )
                    except InvalidTariffError as exc:
                        raise ApiProblemError("validation") from exc
                    total = format(price.amount, ".2f")
        return Availability(
            total_price=total,
            periods=[
                AvailablePeriod(start_date=r["range_start"], end_date=r["range_end"])
                for r in periods
            ],
        )

    @router.get("/moderation/listing-versions")
    async def moderation_queue(
        request: Request, limit: Limit = 20, cursor: Cursor = None
    ) -> QueuePage:
        actor = await read_account(request, get_account_service())
        if not actor.is_moderator or actor.status != "ACTIVE":
            raise ApiProblemError("forbidden")
        scope = f"moderation:{actor.id}"
        position = None if cursor is None else cursors.read(scope, cursor)
        try:
            async with connections() as connection:
                rows = await CatalogPostgres(connection).pending(actor.id, position, limit + 1)
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        candidates = [Candidate.model_validate(dict(row)) for row in rows[:limit]]
        following = (
            cursors.issue(scope, candidates[-1].created_at, candidates[-1].id)
            if len(rows) > limit
            else None
        )
        return QueuePage(items=candidates, next_cursor=following)

    @router.post("/listings/{id}/versions/{version_id}/moderation-decisions", status_code=201)
    async def decide(
        id: UUID, version_id: UUID, data: DecisionRequest, request: Request, response: Response
    ) -> DecisionReply:
        actor = await read_account(request, get_account_service())
        if not actor.is_moderator or actor.status != "ACTIVE":
            raise ApiProblemError("forbidden")
        if data.outcome != "APPROVED" and not data.reason:
            raise ApiProblemError(
                "validation", errors=[{"field": "body.reason", "code": "reason_required"}]
            )
        try:
            async with connections() as connection:
                row = await CatalogPostgres(connection).decide(
                    id, version_id, actor.id, data.outcome, data.reason or None
                )
        except ModeratorRequiredError:
            raise ApiProblemError("forbidden") from None
        except MissingListingVersionError:
            raise ApiProblemError("not-found") from None
        except AlreadyDecidedError:
            raise ApiProblemError("already-decided") from None
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        response.headers["Location"] = (
            f"/v1/listings/{id}/versions/{version_id}/moderation-decisions/{row['id']}"
        )
        return DecisionReply(id=row["id"], outcome=row["outcome"], created_at=row["created_at"])

    @router.get("/listings/{id}/versions/{version_id}/moderation-decisions/{decision_id}")
    async def read_decision(
        id: UUID, version_id: UUID, decision_id: UUID, request: Request
    ) -> DecisionDetails:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                row = await CatalogPostgres(connection).decision(
                    id, version_id, decision_id, actor.id
                )
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        if row is None:
            raise ApiProblemError("not-found")
        return DecisionDetails.model_validate(dict(row))

    return router
