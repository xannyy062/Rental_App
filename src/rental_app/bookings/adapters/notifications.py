from uuid import UUID

import structlog

logger = structlog.get_logger()


class LoggingBookingNotifier:
    def booking_created(self, booking_id: UUID) -> None:
        logger.info("booking_notification_simulated", booking_id=str(booking_id))
