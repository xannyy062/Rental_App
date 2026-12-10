from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import asyncpg
import structlog
from fastapi import FastAPI

from rental_app.api.middleware import RequestContextMiddleware, internal_server_error
from rental_app.api.system import router as system_router
from rental_app.bookings.api.bookings import BookingOperation, create_bookings_router
from rental_app.bookings.bootstrap import create_booking_service, run_postgres_booking
from rental_app.bookings.domain.models import Booking
from rental_app.bookings.services.booking_service import BookingService
from rental_app.config import Settings, get_settings

logger = structlog.get_logger()


def create_app(
    settings: Settings | None = None, *, booking_service: BookingService | None = None
) -> FastAPI:
    resolved_settings = get_settings() if settings is None else settings
    demo_enabled = resolved_settings.environment in {"development", "test"}
    use_postgres = (
        demo_enabled and booking_service is None and resolved_settings.booking_store == "postgres"
    )
    pool: asyncpg.Pool | None = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        nonlocal pool
        async with AsyncExitStack() as stack:
            if use_postgres:
                # asyncpg accepts the native PostgreSQL URI without a driver suffix.
                dsn = "postgresql://" + str(resolved_settings.database_url).split("://", 1)[1]
                pool = await stack.enter_async_context(
                    asyncpg.create_pool(dsn, min_size=1, max_size=5, timeout=5, command_timeout=10)
                )
            logger.info(
                "service_started",
                version=resolved_settings.app_version,
                environment=resolved_settings.environment,
                port=resolved_settings.port,
            )
            try:
                yield
            finally:
                pool = None

    app = FastAPI(title="Rental App API", version=resolved_settings.app_version, lifespan=lifespan)

    def app_settings() -> Settings:
        return resolved_settings

    app.dependency_overrides[get_settings] = app_settings
    app.add_middleware(RequestContextMiddleware)
    app.add_exception_handler(Exception, internal_server_error)
    app.include_router(system_router)
    if demo_enabled:
        service = booking_service
        if service is None and not use_postgres:
            service = create_booking_service()

        async def execute_booking(operation: BookingOperation) -> Booking:
            if service is not None:
                return operation(service)
            if pool is None:
                raise RuntimeError("The booking database pool is not running")
            return await run_postgres_booking(pool, operation)

        app.include_router(create_bookings_router(execute_booking))
    return app
