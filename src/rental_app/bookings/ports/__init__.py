from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from rental_app.bookings.domain.models import Booking
from rental_app.bookings.domain.values import DateRange, RentalType


@dataclass(frozen=True)
class ApprovedListing:
    landlord_id: UUID
    availability_unit_id: UUID
    version_id: UUID
    tariffs: Mapping[RentalType, Decimal]
    available_periods: tuple[DateRange, ...]
    terms: str


class ListingReader(Protocol):
    def get_approved_listing(self, listing_id: UUID) -> ApprovedListing | None:
        """Return the approved snapshot of a published listing, if available."""
        ...


class DemoUserReader(Protocol):
    def exists(self, user_id: UUID) -> bool: ...


class BookingStoreError(RuntimeError):
    """Booking storage could not complete its operation."""


class BookingStore(Protocol):
    def reserve(self, build_booking: Callable[[], Booking]) -> Booking:
        """Call the builder once inside the atomic operation, including its clock read.

        Check conflicts and save the booking with its block together. On failure,
        leave storage unchanged. Return only after the operation is complete.
        """
        ...


class BookingNotifier(Protocol):
    def booking_created(self, booking_id: UUID) -> None: ...
