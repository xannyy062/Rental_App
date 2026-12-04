from collections.abc import Callable
from datetime import date, datetime
from uuid import UUID

from rental_app.bookings.domain.errors import BookingError, InvalidPeriod, InvalidTariffError
from rental_app.bookings.domain.models import Booking, RentalTerms
from rental_app.bookings.domain.rules import require_distinct_parties
from rental_app.bookings.domain.values import DateRange, Money, RentalType
from rental_app.bookings.ports import BookingNotifier, BookingStore, DemoUserReader, ListingReader


class UnknownDemoTenantError(BookingError):
    """The training scenario does not recognize this tenant."""


class ListingUnavailableError(BookingError):
    """No published, approved listing is available for booking."""


class BookingService:
    def __init__(
        self,
        *,
        users: DemoUserReader,
        listings: ListingReader,
        store: BookingStore,
        clock: Callable[[], datetime],
        new_id: Callable[[], UUID],
        notifier: BookingNotifier,
    ) -> None:
        self._users = users
        self._listings = listings
        self._store = store
        self._clock = clock
        self._new_id = new_id
        self._notifier = notifier

    def create_request(
        self,
        *,
        tenant_id: UUID,
        listing_id: UUID,
        start_date: date,
        end_date: date,
        rental_type: RentalType,
    ) -> Booking:
        if not self._users.exists(tenant_id):
            raise UnknownDemoTenantError()
        listing = self._listings.get_approved_listing(listing_id)
        if listing is None:
            raise ListingUnavailableError()
        require_distinct_parties(tenant_id, listing.landlord_id)
        rate = listing.tariffs.get(rental_type)
        if rate is None:
            raise InvalidTariffError()
        period = DateRange(start_date, end_date)
        if not any(window.contains(period) for window in listing.available_periods):
            raise InvalidPeriod()
        terms = RentalTerms(listing.version_id, period, rental_type, Money(rate), listing.terms)

        def build_booking() -> Booking:
            return Booking(
                id=self._new_id(),
                tenant_id=tenant_id,
                landlord_id=listing.landlord_id,
                listing_id=listing_id,
                availability_unit_id=listing.availability_unit_id,
                rental_terms=terms,
                created_at=self._clock(),
                blocked_period_id=self._new_id(),
            )

        booking = self._store.reserve(build_booking)
        self._notifier.booking_created(booking.id)
        return booking
