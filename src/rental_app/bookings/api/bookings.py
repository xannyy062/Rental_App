from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from threading import Lock
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfoNotFoundError

import structlog
from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError

from rental_app.bookings.domain.errors import (
    DatesUnavailable,
    DeadlineExceeded,
    InvalidPeriod,
    InvalidTariffError,
    PermissionDenied,
)
from rental_app.bookings.domain.models import Booking, RentalTerms
from rental_app.bookings.domain.rules import OMSK, require_distinct_parties
from rental_app.bookings.domain.values import DateRange, Money, RentalType

logger = structlog.get_logger()


class BookingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    listing_id: UUID
    start_date: date
    end_date: date
    rental_type: RentalType


class BookingResponse(BaseModel, frozen=True):
    id: UUID
    status: Literal["PENDING"] = "PENDING"
    start_date: date
    end_date: date
    total_price: Decimal
    currency: Literal["RUB"] = "RUB"
    deadline_at: datetime


@dataclass(frozen=True)
class DemoListing:
    landlord_id: UUID
    availability_unit_id: UUID
    published: bool
    approved_version_id: UUID | None
    tariffs: dict[RentalType, Decimal]
    available_periods: tuple[DateRange, ...]
    terms: str


DEMO_TENANT_ID = UUID("00000000-0000-4000-8000-000000000001")
DEMO_LANDLORD_ID = UUID("00000000-0000-4000-8000-000000000002")
DEMO_LISTING_ID = UUID("00000000-0000-4000-8000-000000000101")
DEMO_USERS = frozenset({DEMO_TENANT_ID, DEMO_LANDLORD_ID})
DEMO_LISTINGS = {
    DEMO_LISTING_ID: DemoListing(
        landlord_id=DEMO_LANDLORD_ID,
        availability_unit_id=UUID("00000000-0000-4000-8000-000000000201"),
        published=True,
        approved_version_id=UUID("00000000-0000-4000-8000-000000000301"),
        tariffs={"daily": Decimal("2500.50"), "monthly": Decimal("30000.00")},
        available_periods=(DateRange(date(2024, 1, 1), date(2100, 1, 1)),),
        terms="Synthetic quiet-hours policy",
    ),
}


def now_utc() -> datetime:
    return datetime.now(UTC)


def create_bookings_router(app: FastAPI) -> APIRouter:
    router = APIRouter(tags=["bookings"])
    lock = Lock()
    bookings: list[Booking] = []
    app.state.pending_bookings = bookings

    @router.post(
        "/bookings",
        status_code=201,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/json": {"schema": BookingRequest.model_json_schema()}},
            },
        },
    )
    async def create_booking(request: Request) -> BookingResponse:
        try:
            data = BookingRequest.model_validate_json(await request.body(), strict=True)
        except ValidationError as error:
            # Use field locations only. Validation inputs can contain private data.
            if any(issue["loc"] == ("tenant_id",) for issue in error.errors(include_input=False)):
                raise HTTPException(401, "Invalid demo tenant") from None
            raise HTTPException(422, "Invalid booking request") from None

        if data.tenant_id not in DEMO_USERS:
            raise HTTPException(401, "Invalid demo tenant")
        listing = DEMO_LISTINGS.get(data.listing_id)
        if listing is None or not listing.published or listing.approved_version_id is None:
            raise HTTPException(404, "Listing unavailable")
        try:
            require_distinct_parties(data.tenant_id, listing.landlord_id)
            rate = listing.tariffs.get(data.rental_type)
            if rate is None:
                raise InvalidTariffError()
            period = DateRange(data.start_date, data.end_date)
            if not any(window.contains(period) for window in listing.available_periods):
                raise InvalidPeriod()
            terms = RentalTerms(
                listing.approved_version_id, period, data.rental_type, Money(rate), listing.terms
            )

            with lock:
                booking = Booking(
                    id=uuid4(),
                    tenant_id=data.tenant_id,
                    landlord_id=listing.landlord_id,
                    listing_id=data.listing_id,
                    availability_unit_id=listing.availability_unit_id,
                    rental_terms=terms,
                    created_at=now_utc(),
                    blocked_period_id=uuid4(),
                )
                if any(
                    saved.blocked_period.conflicts_with(booking.availability_unit_id, period)
                    for saved in bookings
                ):
                    raise DatesUnavailable()
                bookings.append(booking)
        except PermissionDenied:
            raise HTTPException(403, "Cannot book own listing") from None
        except InvalidTariffError:
            raise HTTPException(422, "Tariff unavailable") from None
        except InvalidPeriod:
            raise HTTPException(422, "Invalid or unavailable period") from None
        except DeadlineExceeded:
            raise HTTPException(422, "Check-in has already started") from None
        except DatesUnavailable:
            raise HTTPException(409, "Dates already booked") from None
        except ZoneInfoNotFoundError:
            logger.error("booking_timezone_unavailable", timezone=OMSK)
            raise HTTPException(503, "Booking timezone unavailable") from None
        response = BookingResponse(
            id=booking.id,
            status=booking.status.value,
            start_date=booking.period.start_date,
            end_date=booking.period.end_date,
            total_price=booking.total_price.amount,
            currency=booking.total_price.currency,
            deadline_at=booking.deadline_at,
        )
        logger.info("booking_notification_simulated", booking_id=str(response.id))
        return response

    return router
