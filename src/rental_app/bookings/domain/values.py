from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Literal

from .errors import InvalidPeriod, InvalidTariffError

RentalType = Literal["daily", "monthly"]
KOPECK = Decimal("0.01")


class BookingStatus(StrEnum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    PAID = "PAID"
    SIGNED = "SIGNED"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class DateRange:
    start_date: date
    end_date: date

    def __post_init__(self) -> None:
        for day in (self.start_date, self.end_date):
            if not isinstance(day, date) or isinstance(day, datetime):
                raise InvalidPeriod()
        if self.end_date <= self.start_date:
            raise InvalidPeriod()

    @property
    def nights(self) -> int:
        return (self.end_date - self.start_date).days

    def overlaps(self, other: DateRange) -> bool:
        return self.start_date < other.end_date and other.start_date < self.end_date

    def contains(self, other: DateRange) -> bool:
        return self.start_date <= other.start_date and other.end_date <= self.end_date


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: Literal["RUB"] = "RUB"

    def __post_init__(self) -> None:
        if self.currency != "RUB" or not isinstance(self.amount, Decimal):
            raise InvalidTariffError()
        if not self.amount.is_finite() or self.amount < 0:
            raise InvalidTariffError()

    def rounded(self) -> Money:
        """Settle a charge to kopecks, preserving the original tariff precision."""
        try:
            rounded = self.amount.quantize(KOPECK, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            raise InvalidTariffError() from None
        return Money(rounded)

    def require_positive(self) -> Money:
        if self.amount <= 0:
            raise InvalidTariffError()
        return self
