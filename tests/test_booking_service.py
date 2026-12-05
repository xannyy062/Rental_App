from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Barrier, Event, Lock
from uuid import UUID

import pytest

from rental_app.bookings.adapters.in_memory import InMemoryBookingStore
from rental_app.bookings.domain.errors import (
    BookingError,
    DatesUnavailable,
    DeadlineExceeded,
    InvalidPeriod,
    InvalidTariffError,
    PermissionDenied,
)
from rental_app.bookings.domain.models import Booking
from rental_app.bookings.domain.values import BookingStatus, DateRange, Money, RentalType
from rental_app.bookings.ports import ApprovedListing, BookingNotifier, BookingStore
from rental_app.bookings.services.booking_service import (
    BookingService,
    ListingUnavailableError,
    UnknownDemoTenantError,
)

TENANT = UUID(int=1)
LANDLORD = UUID(int=2)
LISTING = UUID(int=3)
UNIT = UUID(int=4)
VERSION = UUID(int=5)
FIRST_BOOKING_ID = UUID(int=100)
FIRST_BLOCK_ID = UUID(int=101)
NOW = datetime(2032, 1, 1, 3, tzinfo=UTC)
CHECKIN = datetime(2032, 3, 10, 8, tzinfo=UTC)
START = date(2032, 3, 10)
END = date(2032, 3, 12)


class UserStub:
    def exists(self, user_id: UUID) -> bool:
        return user_id in {TENANT, LANDLORD}


class CatalogStub(dict[UUID, ApprovedListing]):
    def get_approved_listing(self, listing_id: UUID) -> ApprovedListing | None:
        return self.get(listing_id)


class NotificationSpy:
    def __init__(self) -> None:
        self.booking_ids: list[UUID] = []

    def booking_created(self, booking_id: UUID) -> None:
        self.booking_ids.append(booking_id)


@dataclass
class Scenario:
    catalog: CatalogStub
    store: InMemoryBookingStore
    notifications: NotificationSpy

    def service(
        self,
        *,
        clock: Callable[[], datetime] = lambda: NOW,
        store: BookingStore | None = None,
        notifier: BookingNotifier | None = None,
    ) -> BookingService:
        return BookingService(
            users=UserStub(),
            listings=self.catalog,
            store=self.store if store is None else store,
            clock=clock,
            new_id=(UUID(int=value) for value in range(100, 140)).__next__,
            notifier=self.notifications if notifier is None else notifier,
        )


@pytest.fixture
def scenario() -> Scenario:
    listing = ApprovedListing(
        landlord_id=LANDLORD,
        availability_unit_id=UNIT,
        version_id=VERSION,
        tariffs={"daily": Decimal("2500.50"), "monthly": Decimal("30000.00")},
        available_periods=(DateRange(date(2032, 3, 1), date(2032, 4, 1)),),
        terms="Agreed quiet hours",
    )
    return Scenario(CatalogStub({LISTING: listing}), InMemoryBookingStore(), NotificationSpy())


def request_booking(
    service: BookingService,
    *,
    tenant_id: UUID = TENANT,
    listing_id: UUID = LISTING,
    start: date = START,
    end: date = END,
    tariff: RentalType = "daily",
) -> Booking:
    return service.create_request(
        tenant_id=tenant_id,
        listing_id=listing_id,
        start_date=start,
        end_date=end,
        rental_type=tariff,
    )


def test_creates_pending_booking_with_injected_time_ids_and_terms(scenario: Scenario) -> None:
    service = scenario.service()

    booking = request_booking(service)

    assert booking.status is BookingStatus.PENDING
    assert booking.created_at == NOW
    assert booking.deadline_at == NOW + timedelta(hours=24)
    assert booking.id == FIRST_BOOKING_ID
    assert booking.blocked_period.id == FIRST_BLOCK_ID
    assert booking.blocked_period.booking_id == FIRST_BOOKING_ID
    assert booking.blocked_period.availability_unit_id == UNIT
    assert booking.blocked_period.active
    assert booking.period == booking.blocked_period.period == DateRange(START, END)
    assert booking.listing_version_id == VERSION
    assert booking.rental_terms.rate == Money(Decimal("2500.50"))
    assert booking.rental_terms.rental_type == "daily"
    assert booking.rental_terms.terms == "Agreed quiet hours"
    assert booking.total_price == Money(Decimal("5001.00"))
    assert scenario.store.snapshot() == (booking,)
    assert scenario.notifications.booking_ids == [booking.id]


def test_existing_booking_keeps_its_snapshot_when_catalog_changes(scenario: Scenario) -> None:
    service = scenario.service()
    initial = request_booking(service)
    listing = scenario.catalog[LISTING]
    new_version = UUID(int=20)
    scenario.catalog[LISTING] = replace(
        listing, version_id=new_version, tariffs={"daily": Decimal(1000)}, terms="Changed terms"
    )

    later = request_booking(service, start=END, end=END + timedelta(days=1))

    assert initial.listing_version_id == listing.version_id
    assert initial.rental_terms.terms == listing.terms
    assert initial.rental_terms.rate == Money(listing.tariffs["daily"])
    assert initial.total_price == Money(Decimal("5001.00"))
    assert later.period.start_date == initial.period.end_date
    assert later.listing_version_id == new_version
    assert later.rental_terms.terms == "Changed terms"
    assert later.total_price == Money(Decimal("1000.00"))


@pytest.mark.parametrize(
    ("tenant", "listing", "start", "end", "error"),
    [
        pytest.param(
            UUID(int=999), LISTING, START, END, UnknownDemoTenantError, id="unknown-tenant"
        ),
        pytest.param(
            TENANT, UUID(int=999), START, END, ListingUnavailableError, id="no-approved-listing"
        ),
        pytest.param(LANDLORD, LISTING, START, END, PermissionDenied, id="own-listing"),
        pytest.param(TENANT, LISTING, date(2032, 2, 29), END, InvalidPeriod, id="outside-window"),
        pytest.param(TENANT, LISTING, START, START, InvalidPeriod, id="empty-period"),
    ],
)
def test_invalid_request_never_persists_or_notifies(
    scenario: Scenario,
    tenant: UUID,
    listing: UUID,
    start: date,
    end: date,
    error: type[BookingError],
) -> None:
    service = scenario.service()

    with pytest.raises(error):
        request_booking(service, tenant_id=tenant, listing_id=listing, start=start, end=end)

    assert scenario.store.snapshot() == ()
    assert scenario.notifications.booking_ids == []


def test_rejects_missing_tariff(scenario: Scenario) -> None:
    scenario.catalog[LISTING] = replace(scenario.catalog[LISTING], tariffs={"daily": Decimal(100)})

    with pytest.raises(InvalidTariffError):
        request_booking(scenario.service(), tariff="monthly")

    assert scenario.store.snapshot() == ()
    assert scenario.notifications.booking_ids == []


@pytest.mark.parametrize("tariff", ["daily", "monthly"], ids=["same-tariff", "other-tariff"])
def test_rejects_overlaps_across_listing_versions_and_tariffs(
    scenario: Scenario, tariff: RentalType
) -> None:
    service = scenario.service()
    first = request_booking(service)
    scenario.catalog[LISTING] = replace(scenario.catalog[LISTING], version_id=UUID(int=20))

    with pytest.raises(DatesUnavailable):
        request_booking(service, tariff=tariff)

    assert scenario.store.snapshot() == (first,)
    assert scenario.notifications.booking_ids == [first.id]


def test_same_period_can_be_booked_on_another_unit(scenario: Scenario) -> None:
    service = scenario.service()
    first = request_booking(service)
    other_listing = UUID(int=21)
    scenario.catalog[other_listing] = replace(
        scenario.catalog[LISTING], availability_unit_id=UUID(int=22)
    )

    second = request_booking(service, listing_id=other_listing)

    assert second.period == first.period
    assert second.availability_unit_id != first.availability_unit_id
    assert scenario.store.snapshot() == (first, second)


def test_cannot_create_booking_at_checkin(scenario: Scenario) -> None:
    service = scenario.service(clock=lambda: CHECKIN)

    with pytest.raises(DeadlineExceeded):
        request_booking(service)

    assert scenario.store.snapshot() == ()
    assert scenario.notifications.booking_ids == []


def test_store_failure_before_write_prevents_notification(scenario: Scenario) -> None:
    class FailingStore(InMemoryBookingStore):
        def reserve(self, build_booking: Callable[[], Booking]) -> Booking:
            def fail_before_write() -> Booking:
                build_booking()
                raise OSError("Storage unavailable")

            return super().reserve(fail_before_write)

    store = FailingStore()
    service = scenario.service(store=store)

    with pytest.raises(OSError, match="Storage unavailable"):
        request_booking(service)

    assert store.snapshot() == ()
    assert scenario.notifications.booking_ids == []


def test_notification_observes_committed_booking_without_holding_lock(scenario: Scenario) -> None:
    with ThreadPoolExecutor(max_workers=1) as pool:

        class ObservingNotifier(NotificationSpy):
            def booking_created(self, booking_id: UUID) -> None:
                # Another thread must be able to acquire the store's lock during notification.
                visible = pool.submit(scenario.store.snapshot).result(timeout=5)
                assert [booking.id for booking in visible] == [booking_id]
                super().booking_created(booking_id)

        observer = ObservingNotifier()
        booking = request_booking(scenario.service(notifier=observer))

    assert observer.booking_ids == [booking.id]


def test_notification_failure_propagates_after_booking_is_saved(scenario: Scenario) -> None:
    class FailingNotifier:
        def booking_created(self, booking_id: UUID) -> None:
            raise RuntimeError("Notification failed")

    service = scenario.service(notifier=FailingNotifier())

    with pytest.raises(RuntimeError, match="Notification failed"):
        request_booking(service)

    assert [booking.id for booking in scenario.store.snapshot()] == [FIRST_BOOKING_ID]
    with pytest.raises(DatesUnavailable):
        request_booking(service)


def test_concurrent_service_requests_save_one_booking_and_publish_one_event(
    scenario: Scenario,
) -> None:
    service = scenario.service()
    workers = 8
    gate = Barrier(workers)

    def book(index: int) -> Booking | None:
        gate.wait(timeout=10)
        try:
            return request_booking(service, tariff="daily" if index % 2 == 0 else "monthly")
        except DatesUnavailable:
            return None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        bookings = [booking for booking in pool.map(book, range(workers)) if booking is not None]

    assert len(bookings) == 1
    assert scenario.store.snapshot() == tuple(bookings)
    assert scenario.notifications.booking_ids == [bookings[0].id]


def test_reads_clock_after_waiting_for_store_lock(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting = Event()
    clock_values: list[datetime] = []
    now = CHECKIN - timedelta(microseconds=1)

    class ObservedLock:
        def __init__(self) -> None:
            self.lock = Lock()

        def __enter__(self) -> None:
            if self.lock.locked():
                waiting.set()
            self.lock.acquire()

        def __exit__(self, *_: object) -> None:
            self.lock.release()

    def clock() -> datetime:
        clock_values.append(now)
        return now

    observed = ObservedLock()
    monkeypatch.setattr(scenario.store, "_lock", observed)
    service = scenario.service(clock=clock)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with observed.lock:
            attempt = pool.submit(request_booking, service)
            assert waiting.wait(timeout=5)
            assert clock_values == []
            now = CHECKIN
        with pytest.raises(DeadlineExceeded):
            attempt.result(timeout=5)

    assert clock_values == [CHECKIN]
    assert scenario.store.snapshot() == ()
    assert scenario.notifications.booking_ids == []
