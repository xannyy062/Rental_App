from datetime import date
from decimal import Decimal
from typing import cast
from uuid import UUID

import pytest

from rental_app.bookings.domain import pricing
from rental_app.bookings.domain.errors import InvalidTariffError
from rental_app.bookings.domain.models import RentalTerms
from rental_app.bookings.domain.pricing import PricingStrategy, daily_price, monthly_price
from rental_app.bookings.domain.values import DateRange, Money, RentalType


@pytest.mark.parametrize(
    ("strategy", "start", "end", "rate", "expected"),
    [
        pytest.param(daily_price, "2032-03-10", "2032-03-13", "1.005", "3.015", id="daily-raw"),
        pytest.param(monthly_price, "2032-02-01", "2032-02-03", "2900", "200", id="leap-february"),
        pytest.param(monthly_price, "2032-12-31", "2033-01-02", "3100", "200", id="year-boundary"),
    ],
)
def test_price_strategies_return_unrounded_amounts(
    strategy: PricingStrategy, start: str, end: str, rate: str, expected: str
) -> None:
    period = DateRange(date.fromisoformat(start), date.fromisoformat(end))

    amount = strategy(period, Decimal(rate))

    assert amount == Decimal(expected)


@pytest.mark.parametrize("unsupported", ["weekly", ["daily"]], ids=["unknown", "unhashable"])
def test_unsupported_tariff_still_raises_domain_error(unsupported: object) -> None:
    period = DateRange(date(2032, 3, 10), date(2032, 3, 12))

    with pytest.raises(InvalidTariffError):
        pricing.calculate_price(period, cast(RentalType, unsupported), Money(Decimal(100)))


def test_additional_strategy_works_through_rental_terms(monkeypatch: pytest.MonkeyPatch) -> None:
    tariff = cast(RentalType, "experimental")
    period = DateRange(date(2032, 3, 10), date(2032, 3, 12))
    rate = Money(Decimal("3.01"))

    def experimental_price(stay: DateRange, amount: Decimal) -> Decimal:
        return amount / stay.nights

    with monkeypatch.context() as temporary:
        temporary.setitem(pricing._PRICE_STRATEGIES, tariff, experimental_price)
        terms = RentalTerms(UUID(int=1), period, tariff, rate, "Test terms")

    assert terms.total_price == Money(Decimal("1.51"))
    assert terms.rate == rate
    with pytest.raises(InvalidTariffError):
        pricing.calculate_price(period, tariff, rate)


@pytest.mark.parametrize(
    ("kind", "start", "end", "rate", "total"),
    [
        ("daily", date(2032, 4, 10), date(2032, 4, 11), "10", "10.00"),
        ("daily", date(2032, 4, 30), date(2032, 5, 2), "10.01", "20.02"),
        ("monthly", date(2032, 4, 30), date(2032, 5, 2), "30", "1.97"),
        ("monthly", date(2032, 4, 10), date(2032, 4, 11), "30.15", "1.01"),
    ],
)
def test_tariff_calendar_amount_pairwise(
    kind: RentalType, start: date, end: date, rate: str, total: str
) -> None:
    price = pricing.calculate_price(DateRange(start, end), kind, Money(Decimal(rate)))
    assert price.amount == Decimal(total)
