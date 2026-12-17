from calendar import monthrange
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from math import lcm

from .errors import InvalidTariffError
from .values import DateRange, Money, RentalType

type PricingStrategy = Callable[[DateRange, Decimal], Decimal]

MONTH_DAY_DENOMINATOR = lcm(28, 29, 30, 31)
# Booking and settlement amounts share the NUMERIC(14, 2) contract.
MAX_TOTAL = Decimal("999999999999.99")


def daily_price(period: DateRange, rate: Decimal) -> Decimal:
    return rate * period.nights


def monthly_price(period: DateRange, rate: Decimal) -> Decimal:
    # Sum integer weights so fractional month charges are rounded only once.
    weighted_nights = 0
    cursor = period.start_date
    while cursor < period.end_date:
        month_days = monthrange(cursor.year, cursor.month)[1]
        nights = min((period.end_date - cursor).days, month_days - cursor.day + 1)
        weighted_nights += nights * (MONTH_DAY_DENOMINATOR // month_days)
        cursor += timedelta(days=nights)
    return rate * weighted_nights / MONTH_DAY_DENOMINATOR


_PRICE_STRATEGIES: dict[RentalType, PricingStrategy] = {
    "daily": daily_price,
    "monthly": monthly_price,
}


def calculate_price(period: DateRange, rental_type: RentalType, rate: Money) -> Money:
    amount = rate.require_positive().amount
    try:
        strategy = _PRICE_STRATEGIES[rental_type]
    except (KeyError, TypeError):
        raise InvalidTariffError() from None
    total = Money(strategy(period, amount)).rounded().require_positive()
    if total.amount > MAX_TOTAL:
        raise InvalidTariffError()
    return total
