from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from rental_app.bookings.domain.errors import (
    BookingError,
    DeadlineExceeded,
    InvalidPeriod,
    InvalidTariffError,
    PermissionDenied,
)
from rental_app.bookings.domain.models import Booking, RentalTerms
from rental_app.bookings.domain.rules import (
    calculate_price,
    can_cancel,
    response_deadline,
    stay_times,
)
from rental_app.bookings.domain.values import BookingStatus, DateRange, Money, RentalType


def period(start: str, end: str) -> DateRange:
    return DateRange(date.fromisoformat(start), date.fromisoformat(end))


@pytest.mark.parametrize(
    ("status", "tenant", "remaining_hours", "until_deadline", "allowed"),
    [
        ("PENDING", True, 1, 1, True),
        ("PENDING", False, 48, 1, False),
        ("PENDING", True, 48, 0, False),
        ("CONFIRMED", False, 24, 1, True),
        ("PAID", True, 24, 0, False),
        ("SIGNED", True, 24, -1, True),
        ("SIGNED", False, 23, -1, False),
        ("COMPLETED", True, 48, 1, False),
    ],
)
def test_participant_cancellation_window(
    status: str, tenant: bool, remaining_hours: int, until_deadline: int, allowed: bool
) -> None:
    now = datetime(2032, 1, 1, tzinfo=UTC)
    assert (
        can_cancel(
            status,
            is_tenant=tenant,
            instant=now,
            deadline=now + timedelta(hours=until_deadline),
            checkin=now + timedelta(hours=remaining_hours),
        )
        is allowed
    )


def test_booking_amount_fits_settlement_precision() -> None:
    limit = Money(Decimal("999999999999.99"))
    assert calculate_price(period("2032-01-01", "2032-01-02"), "daily", limit) == limit
    with pytest.raises(InvalidTariffError):
        calculate_price(period("2032-01-01", "2032-01-03"), "daily", limit)


def test_period_counts_calendar_nights_and_compares_by_value() -> None:
    overnight = period("2032-12-31", "2033-01-01")

    assert overnight.nights == 1
    assert overnight == DateRange(date(2032, 12, 31), date(2033, 1, 1))


@pytest.mark.parametrize("end_day", [10, 9], ids=["zero-nights", "reversed"])
def test_rejects_empty_or_reversed_period(end_day: int) -> None:
    with pytest.raises(InvalidPeriod):
        DateRange(date(2032, 3, 10), date(2032, 3, end_day))


def test_rejects_instants_as_calendar_dates() -> None:
    with pytest.raises(InvalidPeriod):
        DateRange(datetime(2032, 3, 10, 14), datetime(2032, 3, 11, 12))


@pytest.mark.parametrize(
    ("start_day", "end_day", "overlaps", "contained"),
    [
        pytest.param(9, 11, True, False, id="partial"),
        pytest.param(11, 12, True, True, id="inside"),
        pytest.param(10, 13, True, True, id="identical"),
        pytest.param(13, 14, False, False, id="adjacent"),
    ],
)
def test_period_relations(start_day: int, end_day: int, overlaps: bool, contained: bool) -> None:
    stay = period("2032-03-10", "2032-03-13")
    other = DateRange(date(2032, 3, start_day), date(2032, 3, end_day))

    assert stay.overlaps(other) is overlaps
    assert other.overlaps(stay) is overlaps
    assert stay.contains(other) is contained


def test_money_rounds_half_up_and_compares_by_value() -> None:
    price = Money(Decimal("1.005"))

    assert price.rounded() == Money(Decimal("1.01"))
    assert price.currency == "RUB"
    assert Money(Decimal(0)).amount == Decimal("0.00")


@pytest.mark.parametrize(
    "amount",
    [Decimal("-0.001"), Decimal("NaN"), Decimal("Infinity"), 1.5],
    ids=["negative", "nan", "infinity", "float"],
)
def test_rejects_invalid_monetary_amount(amount: Decimal) -> None:
    with pytest.raises(InvalidTariffError):
        Money(amount)


def test_rejects_non_ruble_currency() -> None:
    with pytest.raises(InvalidTariffError):
        Money(Decimal(10), "USD")


@pytest.mark.parametrize(
    ("tariff", "rate", "start", "end", "expected"),
    [
        pytest.param("daily", "2500.50", "2032-12-31", "2033-01-02", "5001.00", id="two-nights"),
        pytest.param("daily", "1.005", "2032-12-31", "2033-01-02", "2.01", id="exact-rate"),
        pytest.param("monthly", "30000", "2032-04-01", "2032-05-01", "30000.00", id="full-month"),
        pytest.param("monthly", "30000", "2032-04-10", "2032-04-12", "2000.00", id="partial-month"),
        pytest.param("monthly", "30000", "2033-02-28", "2033-03-01", "1071.43", id="28-day-feb"),
        pytest.param("monthly", "30000", "2032-02-29", "2032-03-01", "1034.48", id="29-day-feb"),
        pytest.param("monthly", "30000", "2032-04-30", "2032-05-02", "1967.74", id="30-and-31"),
        pytest.param("monthly", "30000", "2032-12-30", "2033-01-03", "3870.97", id="across-years"),
        pytest.param("monthly", "0.15", "2032-04-10", "2032-04-11", "0.01", id="half-kopeck"),
        pytest.param("monthly", "0.12", "2032-04-30", "2032-05-02", "0.01", id="round-sum-once"),
    ],
)
def test_stay_price(tariff: RentalType, rate: str, start: str, end: str, expected: str) -> None:
    total = calculate_price(period(start, end), tariff, Money(Decimal(rate)))

    assert total.amount == Decimal(expected)


@pytest.mark.parametrize("rate", ["0", "0.01"], ids=["zero-rate", "rounds-to-zero-total"])
def test_rejects_nonpositive_rate_or_total(rate: str) -> None:
    with pytest.raises(InvalidTariffError):
        calculate_price(period("2032-03-01", "2032-03-02"), "monthly", Money(Decimal(rate)))


def test_planned_times_follow_omsk_calendar() -> None:
    checkin, checkout = stay_times(period("2032-12-31", "2033-01-01"))

    assert checkin.isoformat() == "2032-12-31T14:00:00+06:00"
    assert checkout.isoformat() == "2033-01-01T12:00:00+06:00"


@pytest.mark.parametrize(
    ("before", "remaining"),
    [
        pytest.param(timedelta(days=3), timedelta(days=1), id="more-than-24h"),
        pytest.param(timedelta(days=1), timedelta(days=1), id="exactly-24h"),
        pytest.param(timedelta(hours=5), timedelta(hours=5), id="less-than-24h"),
        pytest.param(timedelta(microseconds=1), timedelta(microseconds=1), id="last-microsecond"),
    ],
)
def test_response_window_is_capped_at_checkin(before: timedelta, remaining: timedelta) -> None:
    checkin, _ = stay_times(period("2032-12-31", "2033-01-01"))
    created = checkin.astimezone(UTC) - before

    deadline = response_deadline(created, checkin)

    assert deadline == created + remaining
    assert deadline.tzinfo == checkin.tzinfo


@pytest.mark.parametrize("after", [0, 1], ids=["at-checkin", "after-checkin"])
def test_rejects_arrival_at_or_after_checkin(after: int) -> None:
    checkin, _ = stay_times(period("2032-12-31", "2033-01-01"))

    with pytest.raises(DeadlineExceeded):
        response_deadline(checkin + timedelta(microseconds=after), checkin)


def test_deadline_requires_aware_instants() -> None:
    checkin, _ = stay_times(period("2032-12-31", "2033-01-01"))
    naive = datetime(2032, 1, 1)

    with pytest.raises(BookingError, match="Timezone-aware"):
        response_deadline(naive, checkin)
    with pytest.raises(BookingError, match="Timezone-aware"):
        response_deadline(checkin, naive)


@pytest.fixture
def booking() -> Booking:
    terms = RentalTerms(
        UUID(int=4),
        period("2032-12-31", "2033-01-02"),
        "daily",
        Money(Decimal("30")),
        "Quiet hours",
    )
    return Booking(
        id=UUID(int=1),
        tenant_id=UUID(int=2),
        landlord_id=UUID(int=3),
        listing_id=UUID(int=5),
        availability_unit_id=UUID(int=6),
        rental_terms=terms,
        created_at=datetime(2032, 12, 28, 8, tzinfo=UTC),
        blocked_period_id=UUID(int=7),
    )


def test_pending_booking_owns_matching_active_block(booking: Booking) -> None:
    block = booking.blocked_period

    assert booking.status is BookingStatus.PENDING
    assert booking.confirmed_at is None and booking.checked_in_at is None
    assert booking.total_price == Money(Decimal(60))
    assert booking.listing_version_id == UUID(int=4)
    assert booking.deadline_at == booking.created_at + timedelta(days=1)
    assert block.id == UUID(int=7)
    assert (block.booking_id, block.availability_unit_id, block.period) == (
        booking.id,
        booking.availability_unit_id,
        booking.period,
    )
    assert block.active
    assert block.conflicts_with(booking.availability_unit_id, booking.period)
    assert not replace(block, active=False).conflicts_with(
        booking.availability_unit_id, booking.period
    )


def test_booking_rejects_owner_as_tenant(booking: Booking) -> None:
    with pytest.raises(PermissionDenied):
        replace(booking, tenant_id=booking.landlord_id, blocked_period_id=booking.blocked_period.id)


def test_booking_rejects_creation_at_its_checkin(booking: Booking) -> None:
    with pytest.raises(DeadlineExceeded):
        replace(booking, created_at=booking.checkin_at, blocked_period_id=booking.blocked_period.id)


def test_snapshot_and_derived_booking_fields_are_immutable(booking: Booking) -> None:
    with pytest.raises(FrozenInstanceError):
        booking.rental_terms.terms = "Other terms"
    with pytest.raises(FrozenInstanceError):
        booking.blocked_period.active = False
    with pytest.raises(FrozenInstanceError):
        booking.status = BookingStatus.PAID
    with pytest.raises(TypeError, match="init=False"):
        replace(
            booking,
            blocked_period=replace(booking.blocked_period, booking_id=UUID(int=9)),
            blocked_period_id=booking.blocked_period.id,
        )


def test_booking_status_vocabulary() -> None:
    assert {status.value for status in BookingStatus} == {
        "PENDING",
        "CONFIRMED",
        "PAID",
        "SIGNED",
        "COMPLETED",
        "REJECTED",
        "EXPIRED",
        "CANCELLED",
    }
