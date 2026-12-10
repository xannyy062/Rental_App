from collections.abc import Awaitable, Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfoNotFoundError

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError

from rental_app.bookings.domain.errors import (
    DatesUnavailable,
    DeadlineExceeded,
    InvalidPeriod,
    InvalidTariffError,
    PermissionDenied,
)
from rental_app.bookings.domain.models import Booking
from rental_app.bookings.domain.rules import OMSK
from rental_app.bookings.domain.values import RentalType
from rental_app.bookings.services.booking_service import (
    BookingService,
    ListingUnavailableError,
    UnknownDemoTenantError,
)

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


type BookingOperation = Callable[[BookingService], Booking]


def create_bookings_router(execute: Callable[[BookingOperation], Awaitable[Booking]]) -> APIRouter:
    router = APIRouter(tags=["bookings"])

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

        try:
            booking = await execute(
                lambda service: service.create_request(
                    tenant_id=data.tenant_id,
                    listing_id=data.listing_id,
                    start_date=data.start_date,
                    end_date=data.end_date,
                    rental_type=data.rental_type,
                )
            )
        except UnknownDemoTenantError:
            raise HTTPException(401, "Invalid demo tenant") from None
        except ListingUnavailableError:
            raise HTTPException(404, "Listing unavailable") from None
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
        return BookingResponse(
            id=booking.id,
            status=booking.status.value,
            start_date=booking.period.start_date,
            end_date=booking.period.end_date,
            total_price=booking.total_price.amount,
            currency=booking.total_price.currency,
            deadline_at=booking.deadline_at,
        )

    return router
