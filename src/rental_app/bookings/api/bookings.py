from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from math import lcm
from threading import Lock
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError

RentalType = Literal["daily", "monthly"]
logger = structlog.get_logger()
MONTH_DAY_DENOMINATOR = lcm(28, 29, 30, 31)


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
    available_periods: tuple[tuple[date, date], ...]
    terms: str


@dataclass(frozen=True)
class PendingBooking:
    response: BookingResponse
    tenant_id: UUID
    listing_id: UUID
    landlord_id: UUID
    availability_unit_id: UUID
    approved_version_id: UUID
    rental_type: RentalType
    rate: Decimal
    terms: str
    created_at: datetime
    checkin_at: datetime
    checkout_at: datetime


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
        available_periods=((date(2024, 1, 1), date(2100, 1, 1)),),
        terms="Synthetic quiet-hours policy",
    ),
}


def now_utc() -> datetime:
    return datetime.now(UTC)


def create_bookings_router(app: FastAPI) -> APIRouter:
    router = APIRouter(tags=["bookings"])
    lock = Lock()
    bookings: list[PendingBooking] = []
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
        if data.tenant_id == listing.landlord_id:
            raise HTTPException(403, "Cannot book own listing")
        rate = listing.tariffs.get(data.rental_type)
        start, end = data.start_date, data.end_date
        if rate is None:
            raise HTTPException(422, "Tariff unavailable")
        if end <= start or not any(a <= start and end <= b for a, b in listing.available_periods):
            raise HTTPException(422, "Invalid or unavailable period")

        try:
            omsk = ZoneInfo("Asia/Omsk")
        except ZoneInfoNotFoundError:
            logger.error("booking_timezone_unavailable", timezone="Asia/Omsk")
            raise HTTPException(503, "Booking timezone unavailable") from None
        checkin_at = datetime.combine(start, time(14), omsk)
        checkout_at = datetime.combine(end, time(12), omsk)

        if data.rental_type == "daily":
            total = rate * (end - start).days
        else:
            # Use a common denominator to avoid rounding individual month charges.
            weighted_nights = 0
            cursor = start
            while cursor < end:
                month_days = monthrange(cursor.year, cursor.month)[1]
                nights = min((end - cursor).days, month_days - cursor.day + 1)
                weighted_nights += nights * (MONTH_DAY_DENOMINATOR // month_days)
                cursor += timedelta(days=nights)
            total = rate * weighted_nights / MONTH_DAY_DENOMINATOR
        total = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        with lock:
            created_at = now_utc()
            if created_at >= checkin_at:
                raise HTTPException(422, "Check-in has already started")
            # Each record is both a PENDING booking and its active interval.
            if any(
                booking.availability_unit_id == listing.availability_unit_id
                and start < booking.response.end_date
                and booking.response.start_date < end
                for booking in bookings
            ):
                raise HTTPException(409, "Dates already booked")
            response = BookingResponse(
                id=uuid4(),
                start_date=start,
                end_date=end,
                total_price=total,
                deadline_at=min(created_at + timedelta(hours=24), checkin_at).astimezone(omsk),
            )
            bookings.append(
                PendingBooking(
                    response=response,
                    tenant_id=data.tenant_id,
                    listing_id=data.listing_id,
                    landlord_id=listing.landlord_id,
                    availability_unit_id=listing.availability_unit_id,
                    approved_version_id=listing.approved_version_id,
                    rental_type=data.rental_type,
                    rate=rate,
                    terms=listing.terms,
                    created_at=created_at,
                    checkin_at=checkin_at,
                    checkout_at=checkout_at,
                )
            )

        logger.info("booking_notification_simulated", booking_id=str(response.id))
        return response

    return router
