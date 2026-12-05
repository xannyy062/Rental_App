from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

import structlog
from fastapi import FastAPI

from rental_app.api.middleware import RequestContextMiddleware, internal_server_error
from rental_app.api.system import router as system_router
from rental_app.bookings.adapters.demo_catalog import DemoListings, DemoUsers
from rental_app.bookings.adapters.in_memory import InMemoryBookingStore
from rental_app.bookings.adapters.notifications import LoggingBookingNotifier
from rental_app.bookings.api.bookings import create_bookings_router
from rental_app.bookings.services.booking_service import BookingService
from rental_app.config import Settings, get_settings

logger = structlog.get_logger()


def create_app(
    settings: Settings | None = None, *, booking_service: BookingService | None = None
) -> FastAPI:
    resolved_settings = get_settings() if settings is None else settings

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "service_started",
            version=resolved_settings.app_version,
            environment=resolved_settings.environment,
            port=resolved_settings.port,
        )
        yield

    app = FastAPI(title="Rental App API", version=resolved_settings.app_version, lifespan=lifespan)

    def app_settings() -> Settings:
        return resolved_settings

    app.dependency_overrides[get_settings] = app_settings
    app.add_middleware(RequestContextMiddleware)
    app.add_exception_handler(Exception, internal_server_error)
    app.include_router(system_router)
    if resolved_settings.environment in {"development", "test"}:
        if booking_service is None:
            booking_service = BookingService(
                users=DemoUsers(),
                listings=DemoListings(),
                store=InMemoryBookingStore(),
                clock=lambda: datetime.now(UTC),
                new_id=uuid4,
                notifier=LoggingBookingNotifier(),
            )
        app.include_router(create_bookings_router(booking_service))
    return app
