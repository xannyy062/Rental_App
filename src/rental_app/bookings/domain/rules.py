from calendar import monthrange
from datetime import UTC, datetime, time, timedelta
from math import lcm
from uuid import UUID
from zoneinfo import ZoneInfo

from .errors import BookingError, DeadlineExceeded, InvalidTariffError, PermissionDenied
from .values import DateRange, Money, RentalType

OMSK = "Asia/Omsk"
CHECKIN_TIME = time(14)
CHECKOUT_TIME = time(12)
RESPONSE_WINDOW = timedelta(hours=24)
MONTH_DAY_DENOMINATOR = lcm(28, 29, 30, 31)


def require_distinct_parties(tenant_id: UUID, landlord_id: UUID) -> None:
    if tenant_id == landlord_id:
        raise PermissionDenied()


def stay_times(period: DateRange) -> tuple[datetime, datetime]:
    omsk = ZoneInfo(OMSK)
    return (
        datetime.combine(period.start_date, CHECKIN_TIME, omsk),
        datetime.combine(period.end_date, CHECKOUT_TIME, omsk),
    )


def response_deadline(created_at: datetime, checkin_at: datetime) -> datetime:
    if not all(
        isinstance(value, datetime) and value.utcoffset() is not None
        for value in (created_at, checkin_at)
    ):
        raise BookingError("Timezone-aware instants required")
    start, limit = created_at.astimezone(UTC), checkin_at.astimezone(UTC)
    if start >= limit:
        raise DeadlineExceeded()
    return (start + min(RESPONSE_WINDOW, limit - start)).astimezone(checkin_at.tzinfo)


def calculate_price(period: DateRange, rental_type: RentalType, rate: Money) -> Money:
    amount = rate.require_positive().amount
    if rental_type == "daily":
        total = amount * period.nights
    elif rental_type == "monthly":
        # Sum integer weights so fractional month charges are rounded only once.
        weighted_nights = 0
        cursor = period.start_date
        while cursor < period.end_date:
            month_days = monthrange(cursor.year, cursor.month)[1]
            nights = min((period.end_date - cursor).days, month_days - cursor.day + 1)
            weighted_nights += nights * (MONTH_DAY_DENOMINATOR // month_days)
            cursor += timedelta(days=nights)
        total = amount * weighted_nights / MONTH_DAY_DENOMINATOR
    else:
        raise InvalidTariffError()
    return Money(total).rounded().require_positive()
