"""Public HTTP contract for authenticated booking creation and reads."""

import base64
import binascii
import hashlib
import hmac
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfoNotFoundError

from asyncpg import InterfaceError, PostgresError, Record
from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from rental_app.accounts.api import read_account
from rental_app.accounts.service import AccountService
from rental_app.api.problems import ApiProblemError
from rental_app.bookings.domain.errors import (
    DatesUnavailable,
    DeadlineExceeded,
    InvalidPeriod,
    InvalidTariffError,
    PermissionDenied,
)
from rental_app.bookings.domain.values import BookingStatus, RentalType
from rental_app.bookings.ports import BookingStoreError
from rental_app.bookings.services.booking_service import ListingUnavailableError
from rental_app.bookings.v1_booking import (
    BlockedAccountError,
    Connections,
    IdempotencyMismatchError,
    RequestIntent,
    reserve,
)
from rental_app.bookings.v1_storage import PostgresBookingQueries

type BookingRole = Literal["tenant", "landlord"]


class CreateBooking(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing_id: UUID
    start_date: date
    end_date: date
    rental_type: RentalType


class CreatedBooking(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    status: Literal["PENDING"]
    start_date: date
    end_date: date
    total_price: str
    currency: Literal["RUB"]
    deadline_at: datetime


class BookingSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    listing_id: UUID
    status: BookingStatus
    start_date: date
    end_date: date
    created_at: datetime


class BookingPage(BaseModel):
    items: list[BookingSummary]
    next_cursor: str | None


class BookingDetails(BookingSummary):
    total_price: str
    currency: Literal["RUB"]
    deadline_at: datetime
    rental_type: RentalType
    rental_rules: str
    private_address: str | None = None


def summary_fields(row: Record) -> dict[str, object]:
    return {
        "id": row["id"],
        "listing_id": row["listing_id"],
        "status": row["status"],
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "created_at": row["created_at"],
    }


class Cursors:
    def __init__(self, secret: str) -> None:
        self.secret = secret.encode()

    def signature(self, scope: str, data: bytes) -> bytes:
        return hmac.digest(
            self.secret, b"booking-cursor:" + scope.encode() + b":" + data, hashlib.sha256
        )

    def issue(self, scope: str, item: BookingSummary) -> str:
        data = f"{item.created_at.isoformat()} {item.id}".encode("ascii")
        return base64.urlsafe_b64encode(self.signature(scope, data) + data).decode("ascii")

    def read(self, scope: str, cursor: str) -> tuple[datetime, UUID]:
        try:
            decoded = base64.b64decode(cursor, altchars=b"-_", validate=True)
            signature, data = decoded[:32], decoded[32:]
            if not hmac.compare_digest(signature, self.signature(scope, data)):
                raise ValueError
            stamp, identifier = data.decode("ascii").split(" ", maxsplit=1)
            created_at = datetime.fromisoformat(stamp)
            if created_at.tzinfo is None:
                raise ValueError
            return created_at, UUID(identifier)
        except (ValueError, binascii.Error):
            raise ApiProblemError(
                "validation", errors=[{"field": "query.cursor", "code": "invalid_cursor"}]
            ) from None


def create_v1_bookings_router(
    get_account_service: Callable[[], AccountService], connections: Connections, secret: str
) -> APIRouter:
    router = APIRouter(prefix="/v1/bookings", tags=["bookings"])
    cursors = Cursors(secret)

    @router.post("", status_code=201)
    async def create_booking(
        data: CreateBooking,
        request: Request,
        response: Response,
        key: Annotated[
            str,
            Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[!-~]+$"),
        ],
    ) -> CreatedBooking:
        account = await read_account(request, get_account_service())
        try:
            payload, created = await reserve(
                connections,
                account.id,
                key,
                RequestIntent(data.listing_id, data.start_date, data.end_date, data.rental_type),
            )
        except (BlockedAccountError, PermissionDenied):
            raise ApiProblemError("forbidden") from None
        except ListingUnavailableError:
            raise ApiProblemError("not-found") from None
        except DatesUnavailable:
            raise ApiProblemError("dates-unavailable") from None
        except IdempotencyMismatchError:
            raise ApiProblemError("idempotency-payload-mismatch") from None
        except (InvalidPeriod, InvalidTariffError, DeadlineExceeded):
            raise ApiProblemError(
                "validation", errors=[{"field": "body", "code": "unavailable_terms"}]
            ) from None
        except (BookingStoreError, PostgresError, InterfaceError, OSError, ZoneInfoNotFoundError):
            raise ApiProblemError("unavailable") from None

        if created:
            response.headers["Location"] = f"/v1/bookings/{payload['id']}"
        else:
            response.status_code = 200
        return CreatedBooking.model_validate(payload)

    @router.get("")
    async def list_my_bookings(
        request: Request,
        role: BookingRole | None = None,
        status: BookingStatus | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
    ) -> BookingPage:
        account = await read_account(request, get_account_service())
        scope = f"{account.id}:{role}:{status}"
        position = None if cursor is None else cursors.read(scope, cursor)
        try:
            async with connections() as connection:
                rows = await PostgresBookingQueries(connection).list(
                    account.id, role, status, position, limit + 1
                )
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        items = [BookingSummary.model_validate(summary_fields(row)) for row in rows[:limit]]
        return BookingPage(
            items=items,
            next_cursor=cursors.issue(scope, items[-1]) if len(rows) > limit else None,
        )

    @router.get("/{id}", response_model_exclude_none=True)
    async def read_my_booking(id: UUID, request: Request) -> BookingDetails:
        account = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                row = await PostgresBookingQueries(connection).find(id, account.id)
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        if row is None:
            raise ApiProblemError("not-found")
        return BookingDetails.model_validate(
            {
                **summary_fields(row),
                "total_price": format(row["total_price"], ".2f"),
                "currency": row["currency"],
                "deadline_at": row["deadline_at"],
                "rental_type": row["rental_type"],
                "rental_rules": row["rental_rules"],
                "private_address": row["private_address"],
            }
        )

    return router
