"""Public HTTP contract for authenticated booking creation and reads."""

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
from rental_app.api.cursors import Cursors
from rental_app.api.problems import ApiProblemError
from rental_app.bookings.domain.errors import (
    DatesUnavailable,
    DeadlineExceeded,
    InvalidPeriod,
    InvalidTariffError,
    PermissionDenied,
)
from rental_app.bookings.domain.rules import can_cancel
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
from rental_app.bookings.v1_history import (
    BookingHistory,
    BookingNotFoundError,
    LandlordRequiredError,
    WrongBookingStateError,
)
from rental_app.bookings.v1_storage import PostgresBookingQueries
from rental_app.catalog.postgres import CatalogPostgres
from rental_app.contracts.postgres import PostgresContracts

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


class BookingChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    old_status: BookingStatus | None
    new_status: BookingStatus
    created_at: datetime
    reason: str | None = None


class BookingChanges(BaseModel):
    items: list[BookingChange]
    checked_in_at: datetime | None


class PdfProgress(BaseModel):
    status: Literal["GENERATING", "READY", "FAILED"]
    attempts: int


class ContractMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    status: Literal["DRAFT", "SIGNED", "VOID"]
    version_id: UUID
    initial: PdfProgress
    final: PdfProgress | None


class ListingPreview(BaseModel):
    id: UUID
    address: str
    photo_ids: list[UUID]


class BookingDetails(BookingSummary):
    role: BookingRole
    can_cancel: bool
    total_price: str
    currency: Literal["RUB"]
    deadline_at: datetime
    rental_type: RentalType
    rental_rules: str
    private_address: str | None = None
    public_listing: ListingPreview | None = None


def summary_fields(row: Record) -> dict[str, object]:
    return {
        "id": row["id"],
        "listing_id": row["listing_id"],
        "status": row["status"],
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "created_at": row["created_at"],
    }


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
        scope = f"bookings:{account.id}:{role}:{status}"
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
            next_cursor=cursors.issue(scope, items[-1].created_at, items[-1].id)
            if len(rows) > limit
            else None,
        )

    @router.get("/{id}", response_model_exclude_none=True)
    async def read_my_booking(id: UUID, request: Request) -> BookingDetails:
        account = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                row = await PostgresBookingQueries(connection).find(id, account.id)
                preview = (
                    await CatalogPostgres(connection).preview(row["listing_id"]) if row else None
                )
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        if row is None:
            raise ApiProblemError("not-found")
        return BookingDetails.model_validate(
            {
                **summary_fields(row),
                "role": row["role"],
                "can_cancel": can_cancel(
                    row["status"],
                    is_tenant=row["role"] == "tenant",
                    instant=row["instant"],
                    deadline=row["deadline_at"],
                    checkin=row["checkin_at"],
                ),
                "total_price": format(row["total_price"], ".2f"),
                "currency": row["currency"],
                "deadline_at": row["deadline_at"],
                "rental_type": row["rental_type"],
                "rental_rules": row["rental_rules"],
                "private_address": row["private_address"],
                "public_listing": dict(preview) if preview else None,
            }
        )

    @router.post("/{id}/rejection", status_code=201)
    async def reject_booking(id: UUID, request: Request, response: Response) -> BookingChange:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                outcome = await BookingHistory(connection).reject(id, actor.id)
        except BookingNotFoundError:
            raise ApiProblemError("not-found") from None
        except LandlordRequiredError:
            raise ApiProblemError("forbidden") from None
        except WrongBookingStateError:
            raise ApiProblemError("booking-state") from None
        except (BookingStoreError, PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        if outcome.expired:
            # Expiration was committed before returning the conflict.
            raise ApiProblemError("booking-state")
        response.headers["Location"] = f"/v1/bookings/{id}/status-changes/{outcome.row['id']}"
        return BookingChange.model_validate(dict(outcome.row))

    @router.post("/{id}/confirmation", status_code=201)
    async def confirm_booking(id: UUID, request: Request, response: Response) -> BookingChange:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                outcome = await BookingHistory(connection).confirm(
                    id, actor.id, PostgresContracts(connection).start_initial
                )
        except BookingNotFoundError:
            raise ApiProblemError("not-found") from None
        except LandlordRequiredError:
            raise ApiProblemError("forbidden") from None
        except WrongBookingStateError:
            raise ApiProblemError("booking-state") from None
        except (BookingStoreError, PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        if outcome.expired:
            raise ApiProblemError("booking-state")
        response.headers["Location"] = f"/v1/bookings/{id}/status-changes/{outcome.row['id']}"
        return BookingChange.model_validate(dict(outcome.row))

    @router.get("/{id}/contract")
    async def read_contract(id: UUID, request: Request) -> ContractMetadata:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                row = await PostgresContracts(connection).read(id, actor.id)
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        if row is None:
            raise ApiProblemError("not-found")
        final_status = row["final_status"]
        return ContractMetadata(
            id=row["id"],
            status=row["status"],
            version_id=row["version_id"],
            initial=PdfProgress(status=row["initial_status"], attempts=row["initial_attempts"]),
            final=(
                None
                if final_status is None
                else PdfProgress(status=final_status, attempts=row["final_attempts"])
            ),
        )

    @router.get("/{id}/status-changes")
    async def booking_history(id: UUID, request: Request) -> BookingChanges:
        actor = await read_account(request, get_account_service())
        try:
            async with (
                connections() as connection,
                connection.transaction(isolation="repeatable_read", readonly=True),
            ):
                checked_in, events = await BookingHistory(connection).read(id, actor.id)
        except BookingNotFoundError:
            raise ApiProblemError("not-found") from None
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        return BookingChanges(
            checked_in_at=checked_in,
            items=[BookingChange.model_validate(dict(event)) for event in events],
        )

    @router.get("/{id}/status-changes/{change_id}")
    async def read_booking_change(id: UUID, change_id: UUID, request: Request) -> BookingChange:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                row = await BookingHistory(connection).change(id, change_id, actor.id)
        except BookingNotFoundError:
            raise ApiProblemError("not-found") from None
        except (PostgresError, InterfaceError, OSError):
            raise ApiProblemError("unavailable") from None
        return BookingChange.model_validate(dict(row))

    return router
