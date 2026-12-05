from dataclasses import InitVar, dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from .errors import BookingError
from .pricing import calculate_price
from .rules import require_distinct_parties, response_deadline, stay_times
from .values import BookingStatus, DateRange, Money, RentalType


@dataclass(frozen=True)
class RentalTerms:
    listing_version_id: UUID
    period: DateRange
    rental_type: RentalType
    rate: Money
    terms: str
    total_price: Money = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.listing_version_id, UUID) or not isinstance(self.terms, str):
            raise BookingError("Approved listing version and terms required")
        if not isinstance(self.period, DateRange) or not isinstance(self.rate, Money):
            raise BookingError("Invalid rental terms")
        total = calculate_price(self.period, self.rental_type, self.rate)
        object.__setattr__(self, "total_price", total)


@dataclass(frozen=True)
class BlockedPeriod:
    id: UUID
    booking_id: UUID
    availability_unit_id: UUID
    period: DateRange
    active: bool = True

    def conflicts_with(self, unit_id: UUID, period: DateRange) -> bool:
        return self.active and self.availability_unit_id == unit_id and self.period.overlaps(period)


@dataclass(frozen=True, kw_only=True)
class Booking:
    id: UUID
    tenant_id: UUID
    landlord_id: UUID
    listing_id: UUID
    availability_unit_id: UUID
    rental_terms: RentalTerms
    created_at: datetime
    blocked_period_id: InitVar[UUID]
    status: Literal[BookingStatus.PENDING] = field(init=False, default=BookingStatus.PENDING)
    checkin_at: datetime = field(init=False)
    checkout_at: datetime = field(init=False)
    deadline_at: datetime = field(init=False)
    blocked_period: BlockedPeriod = field(init=False)
    confirmed_at: datetime | None = field(init=False, default=None)
    checked_in_at: datetime | None = field(init=False, default=None)

    def __post_init__(self, blocked_period_id: UUID) -> None:
        identifiers = (
            self.id,
            self.tenant_id,
            self.landlord_id,
            self.listing_id,
            self.availability_unit_id,
            blocked_period_id,
        )
        if not all(isinstance(identifier, UUID) for identifier in identifiers):
            raise BookingError("Booking identifiers required")
        if not isinstance(self.rental_terms, RentalTerms):
            raise BookingError("Rental terms required")
        require_distinct_parties(self.tenant_id, self.landlord_id)
        checkin, checkout = stay_times(self.period)
        object.__setattr__(self, "checkin_at", checkin)
        object.__setattr__(self, "checkout_at", checkout)
        object.__setattr__(self, "deadline_at", response_deadline(self.created_at, checkin))
        block = BlockedPeriod(blocked_period_id, self.id, self.availability_unit_id, self.period)
        object.__setattr__(self, "blocked_period", block)

    @property
    def listing_version_id(self) -> UUID:
        return self.rental_terms.listing_version_id

    @property
    def period(self) -> DateRange:
        return self.rental_terms.period

    @property
    def total_price(self) -> Money:
        return self.rental_terms.total_price
