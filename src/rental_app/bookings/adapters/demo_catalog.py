from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from types import MappingProxyType
from uuid import UUID

from rental_app.bookings.domain.values import DateRange, RentalType
from rental_app.bookings.ports import ApprovedListing


@dataclass(frozen=True)
class DemoListing:
    landlord_id: UUID
    availability_unit_id: UUID
    published: bool
    approved_version_id: UUID | None
    tariffs: Mapping[RentalType, Decimal]
    available_periods: tuple[DateRange, ...]
    terms: str


DEMO_TENANT_ID = UUID("00000000-0000-4000-8000-000000000001")
DEMO_LANDLORD_ID = UUID("00000000-0000-4000-8000-000000000002")
DEMO_LISTING_ID = UUID("00000000-0000-4000-8000-000000000101")
DEMO_USERS = frozenset({DEMO_TENANT_ID, DEMO_LANDLORD_ID})
DEMO_LISTINGS = MappingProxyType(
    {
        DEMO_LISTING_ID: DemoListing(
            landlord_id=DEMO_LANDLORD_ID,
            availability_unit_id=UUID("00000000-0000-4000-8000-000000000201"),
            published=True,
            approved_version_id=UUID("00000000-0000-4000-8000-000000000301"),
            tariffs=MappingProxyType({"daily": Decimal("2500.50"), "monthly": Decimal("30000.00")}),
            available_periods=(DateRange(date(2024, 1, 1), date(2100, 1, 1)),),
            terms="Synthetic quiet-hours policy",
        ),
    }
)


class DemoUsers:
    def exists(self, user_id: UUID) -> bool:
        return user_id in DEMO_USERS


class DemoListings:
    def __init__(self, listings: Mapping[UUID, DemoListing] = DEMO_LISTINGS) -> None:
        self._listings = listings

    def get_approved_listing(self, listing_id: UUID) -> ApprovedListing | None:
        listing = self._listings.get(listing_id)
        if listing is None or not listing.published or listing.approved_version_id is None:
            return None
        return ApprovedListing(
            landlord_id=listing.landlord_id,
            availability_unit_id=listing.availability_unit_id,
            version_id=listing.approved_version_id,
            tariffs=MappingProxyType(dict(listing.tariffs)),
            available_periods=listing.available_periods,
            terms=listing.terms,
        )
