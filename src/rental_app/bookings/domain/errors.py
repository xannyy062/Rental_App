class BookingError(ValueError):
    """A booking rule was violated."""


class InvalidPeriodError(BookingError):
    """Invalid calendar dates or a stay outside the available period."""


class InvalidTariffError(BookingError):
    """Unsupported tariff or invalid monetary amount."""


class PermissionDeniedError(BookingError):
    """A tenant cannot book their own listing."""


class DeadlineExceededError(BookingError):
    """Check-in has already started."""


class DatesUnavailableError(BookingError):
    """An active block occupies the requested dates."""


# Public domain vocabulary used by callers and the booking model.
InvalidPeriod = InvalidPeriodError
PermissionDenied = PermissionDeniedError
DeadlineExceeded = DeadlineExceededError
DatesUnavailable = DatesUnavailableError
