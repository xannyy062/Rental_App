from datetime import UTC, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from .errors import BookingError, DeadlineExceeded, PermissionDenied
from .pricing import calculate_price as calculate_price
from .values import DateRange

OMSK = "Asia/Omsk"
CHECKIN_TIME = time(14)
CHECKOUT_TIME = time(12)
RESPONSE_WINDOW = timedelta(hours=24)


def can_cancel(
    status: str, *, is_tenant: bool, instant: datetime, deadline: datetime, checkin: datetime
) -> bool:
    """Ordinary cancellation by an existing participant, including the 24-hour boundary."""
    if status in {"PENDING", "CONFIRMED", "PAID"} and instant >= deadline:
        return False
    if status == "PENDING":
        return is_tenant
    return status in {"CONFIRMED", "PAID", "SIGNED"} and checkin - instant >= timedelta(hours=24)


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
