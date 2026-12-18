"""Owner listing creation and full version submissions."""

import json
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from itertools import pairwise
from re import fullmatch
from typing import Annotated, Literal, Self
from uuid import UUID

from asyncpg import InterfaceError, PostgresError, Record
from fastapi import APIRouter, Request, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from rental_app.accounts.api import read_account
from rental_app.accounts.service import AccountService
from rental_app.api.problems import ApiProblemError
from rental_app.bookings.v1_booking import Connections
from rental_app.catalog.submission_postgres import PostgresSubmissions
from rental_app.catalog.submissions import (
    Address,
    DuplicateAddressError,
    InvalidReferencesError,
    ListingAddressNotFoundError,
    ListingOwnerRequiredError,
    Submission,
)

AddressPart = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[\p{L}\p{N}\p{Zs}./-]+$"
    ),
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SubmissionAddress(Input):
    city: Literal["Омск"]
    street: AddressPart
    building: Annotated[
        str, StringConstraints(min_length=1, max_length=30, pattern=r"^[\p{L}\p{N}./-]+$")
    ]
    apartment: Annotated[
        str, StringConstraints(min_length=1, max_length=20, pattern=r"^[\p{L}\p{N}./-]+$")
    ]


class TariffInput(Input):
    type: Literal["daily", "monthly"]
    rate: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]

    @field_validator("rate", mode="before")
    @classmethod
    def require_money_string(cls, value: object) -> object:
        if not isinstance(value, str) or not fullmatch(r"[0-9]{1,12}\.[0-9]{2}", value):
            raise ValueError("Expected fixed precision amount as a string")
        return value


class DatesInput(Input):
    start: date
    end: date


class VersionInput(Input):
    district: ShortText
    rooms: Annotated[int, Field(strict=True, ge=1, le=30)]
    description: Annotated[str, StringConstraints(min_length=1, max_length=5_000)]
    rules: Annotated[str, StringConstraints(max_length=5_000)]
    latitude: Annotated[Decimal, Field(ge=-90, le=90, decimal_places=6)] | None = None
    longitude: Annotated[Decimal, Field(ge=-180, le=180, decimal_places=6)] | None = None
    tariffs: Annotated[list[TariffInput], Field(min_length=1, max_length=2)]
    availability: Annotated[list[DatesInput], Field(min_length=1, max_length=100)]
    photo_ids: Annotated[list[UUID], Field(min_length=1, max_length=10)]
    amenity_ids: Annotated[list[UUID], Field(max_length=40)] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_coherence(self) -> Self:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Both coordinates must be present together")
        if (
            len({t.type for t in self.tariffs}) != len(self.tariffs)
            or len(set(self.photo_ids)) != len(self.photo_ids)
            or len(set(self.amenity_ids)) != len(self.amenity_ids)
        ):
            raise ValueError("Repeated option or reference")
        ordered = sorted((d.start, d.end) for d in self.availability)
        if any(start >= end for start, end in ordered) or any(
            previous[1] > following[0] for previous, following in pairwise(ordered)
        ):
            raise ValueError("Invalid or overlapping availability")
        return self

    def submission(self) -> Submission:
        return Submission(
            self.district,
            self.rooms,
            self.description,
            self.rules,
            self.latitude,
            self.longitude,
            tuple((t.type, t.rate) for t in self.tariffs),
            tuple((d.start, d.end) for d in self.availability),
            tuple(self.photo_ids),
            tuple(self.amenity_ids),
        )


class InitialListing(VersionInput):
    address: SubmissionAddress


class VersionReply(BaseModel):
    id: UUID
    listing_id: UUID
    version_number: int
    moderation_status: str
    created_at: datetime


class EditableVersion(VersionReply):
    fields: dict[str, object] | None = None


def to_reply(row: Record) -> VersionReply:
    return VersionReply(
        id=row["id"],
        listing_id=row["listing_id"],
        version_number=row["version_number"],
        moderation_status=row["moderation_status"],
        created_at=row["created_at"],
    )


def create_listing_submissions_router(
    get_account_service: Callable[[], AccountService], connections: Connections
) -> APIRouter:
    router = APIRouter(prefix="/v1/listings", tags=["catalog"])

    async def active_actor(request: Request) -> UUID:
        actor = await read_account(request, get_account_service())
        if actor.status != "ACTIVE":
            raise ApiProblemError("forbidden")
        return actor.id

    async def submit(
        request: Request,
        response: Response,
        payload: VersionInput,
        address: Address | None = None,
        listing_id: UUID | None = None,
    ) -> VersionReply:
        actor = await active_actor(request)
        try:
            async with connections() as connection:
                row = await PostgresSubmissions(connection).submit(
                    actor, payload.submission(), address, listing_id
                )
        except DuplicateAddressError as exc:
            raise ApiProblemError("duplicate-address") from exc
        except ListingAddressNotFoundError as exc:
            raise ApiProblemError("not-found") from exc
        except ListingOwnerRequiredError as exc:
            raise ApiProblemError("forbidden") from exc
        except InvalidReferencesError as exc:
            raise ApiProblemError("validation") from exc
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        reply = to_reply(row)
        response.headers["Location"] = f"/v1/listings/{reply.listing_id}/versions/{reply.id}"
        return reply

    @router.post("", status_code=201)
    async def create_listing(
        request: Request, response: Response, body: InitialListing
    ) -> VersionReply:
        return await submit(
            request,
            response,
            body,
            Address(body.address.street, body.address.building, body.address.apartment),
        )

    @router.post("/{id}/versions", status_code=201)
    async def create_version(
        request: Request, response: Response, id: UUID, body: VersionInput
    ) -> VersionReply:
        return await submit(request, response, body, listing_id=id)

    @router.get("/{id}/versions/{version_id}", response_model_exclude_none=True)
    async def get_owner_version(
        request: Request, id: UUID, version_id: UUID, include_fields: bool = False
    ) -> EditableVersion:
        actor = await active_actor(request)
        try:
            async with connections() as connection:
                row = await PostgresSubmissions(connection).version(actor, id, version_id)
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if row is None:
            raise ApiProblemError("not-found")
        return EditableVersion(
            **to_reply(row).model_dump(),
            fields=json.loads(row["fields"]) if include_fields else None,
        )

    @router.get("/{id}/versions/{version_id}/photos/{photo_id}")
    async def get_submitted_photo(
        request: Request, id: UUID, version_id: UUID, photo_id: UUID
    ) -> Response:
        actor = await active_actor(request)
        try:
            async with connections() as connection:
                data = await PostgresSubmissions(connection).review_photo(
                    actor, id, version_id, photo_id
                )
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if data is None:
            raise ApiProblemError("not-found")
        return Response(data, media_type="image/jpeg")

    return router
