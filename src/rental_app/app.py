import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from typing import cast

import asyncpg
import structlog
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

from rental_app.accounts.api import create_accounts_router
from rental_app.accounts.ports import AccountStore, AccountStoreError
from rental_app.accounts.postgres import PostgresAccounts
from rental_app.accounts.security import create_credentials
from rental_app.accounts.service import AccountService
from rental_app.api.middleware import RequestContextMiddleware, internal_server_error
from rental_app.api.problems import ApiProblemError, render_problem
from rental_app.api.system import router as system_router
from rental_app.api.v1_bookings import create_v1_bookings_router
from rental_app.api.v1_catalog import create_catalog_router
from rental_app.api.v1_communications import create_communications_router
from rental_app.api.v1_complaints import create_complaints_router
from rental_app.api.v1_contract_pdfs import create_contract_pdf_router
from rental_app.api.v1_listing_submissions import create_listing_submissions_router
from rental_app.api.v1_owner_listings import create_owner_listings_router
from rental_app.api.v1_payments import create_payment_router
from rental_app.api.v1_photos import create_photo_router
from rental_app.api.v1_reviews import create_review_router
from rental_app.api.v1_signatures import create_signatures_router
from rental_app.bookings.api.bookings import BookingOperation, create_bookings_router
from rental_app.bookings.bootstrap import create_booking_service, run_postgres_booking
from rental_app.bookings.domain.models import Booking
from rental_app.bookings.lifecycle import run_lifecycle
from rental_app.bookings.services.booking_service import BookingService
from rental_app.catalog.valkey import ValkeyTariffCache
from rental_app.config import Settings, get_settings
from rental_app.contracts.code_delivery import run_code_delivery
from rental_app.contracts.pdf_jobs import run_worker
from rental_app.contracts.pdf_render import resolve_font
from rental_app.contracts.signatures import CodeSecrets

logger = structlog.get_logger()


def create_app(
    settings: Settings | None = None, *, booking_service: BookingService | None = None
) -> FastAPI:
    resolved_settings = get_settings() if settings is None else settings
    demo_enabled = resolved_settings.environment in {"development", "test"}
    use_postgres = (
        demo_enabled and booking_service is None and resolved_settings.booking_store == "postgres"
    )
    signing_secret = resolved_settings.jwt_signing_secret
    code_secrets = (
        None
        if signing_secret is None
        else CodeSecrets.from_server_secret(signing_secret.get_secret_value())
    )
    pool: asyncpg.Pool | None = None
    accounts: AccountService | None = None
    tariff_cache = (
        None
        if resolved_settings.catalog_valkey_url is None
        else ValkeyTariffCache(
            str(resolved_settings.catalog_valkey_url), resolved_settings.catalog_cache_ttl_seconds
        )
    )

    @asynccontextmanager
    async def connections() -> AsyncIterator[asyncpg.Connection]:
        if pool is None:
            raise ApiProblemError("unavailable")
        async with pool.acquire(timeout=5) as proxy:
            yield cast(asyncpg.Connection, proxy)

    @asynccontextmanager
    async def account_stores(transaction: bool) -> AsyncIterator[AccountStore]:
        try:
            async with connections() as connection:
                if transaction:
                    async with connection.transaction():
                        yield PostgresAccounts(connection)
                else:
                    yield PostgresAccounts(connection)
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError):
            raise AccountStoreError("Account storage is unavailable") from None

    def account_service() -> AccountService:
        if accounts is None:
            raise ApiProblemError("unavailable")
        return accounts

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        nonlocal pool, accounts
        async with AsyncExitStack() as stack:
            if tariff_cache is not None:
                stack.push_async_callback(tariff_cache.close)
            if use_postgres or signing_secret is not None:
                # asyncpg accepts the native PostgreSQL URI without a driver suffix.
                dsn = "postgresql://" + str(resolved_settings.database_url).split("://", 1)[1]
                pool = await stack.enter_async_context(
                    asyncpg.create_pool(dsn, min_size=1, max_size=5, timeout=5, command_timeout=10)
                )
            if signing_secret is not None:
                credentials = await create_credentials(signing_secret.get_secret_value())
                accounts = AccountService(account_stores, credentials)
            logger.info(
                "service_started",
                version=resolved_settings.app_version,
                environment=resolved_settings.environment,
                port=resolved_settings.port,
            )
            pdf_task: asyncio.Task[None] | None = None
            if resolved_settings.local_pdf_worker_enabled:
                if signing_secret is None:
                    raise RuntimeError("The local PDF worker requires the authenticated API")
                font = resolve_font(resolved_settings.local_pdf_font_path)
                pdf_task = asyncio.create_task(run_worker(connections, font))
            code_task: asyncio.Task[None] | None = None
            demo_spool = resolved_settings.local_demo_code_spool
            if demo_spool is not None:
                if not demo_enabled or code_secrets is None:
                    raise RuntimeError("Local demo code delivery requires an authenticated demo")
                code_task = asyncio.create_task(
                    run_code_delivery(connections, code_secrets, demo_spool)
                )
            lifecycle_task: asyncio.Task[None] | None = None
            if resolved_settings.local_booking_lifecycle_enabled:
                if not demo_enabled or signing_secret is None:
                    raise RuntimeError("The local booking lifecycle requires an authenticated demo")
                lifecycle_task = asyncio.create_task(run_lifecycle(connections))
            try:
                yield
            finally:
                if lifecycle_task is not None:
                    lifecycle_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await lifecycle_task
                if code_task is not None:
                    code_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await code_task
                if pdf_task is not None:
                    pdf_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await pdf_task
                pool = None
                accounts = None

    production = resolved_settings.environment == "production"
    app = FastAPI(
        title="Rental App API",
        version=resolved_settings.app_version,
        lifespan=lifespan,
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )

    async def validation_error(request: Request, caught: Exception) -> Response:
        assert isinstance(caught, RequestValidationError)
        error = caught
        if not request.url.path.startswith("/v1/"):
            return await request_validation_exception_handler(request, error)
        issues = error.errors()
        if any(issue["type"] == "json_invalid" for issue in issues):
            return await render_problem(request, ApiProblemError("bad-json"))
        return await render_problem(
            request,
            ApiProblemError(
                "validation",
                errors=[
                    {
                        "field": ".".join(str(item) for item in issue["loc"]),
                        "code": str(issue["type"]),
                    }
                    for issue in issues
                ],
            ),
        )

    async def server_error(request: Request, error: Exception) -> Response:
        if request.url.path.startswith("/v1/"):
            return await render_problem(request, ApiProblemError("internal"))
        return await internal_server_error(request, error)

    def app_settings() -> Settings:
        return resolved_settings

    app.dependency_overrides[get_settings] = app_settings
    if signing_secret is not None:
        origins = frozenset(resolved_settings.auth_allowed_origins)
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Idempotency-Key",
                "X-Request-Id",
                "X-Expected-Account",
            ],
        )
        app.include_router(create_accounts_router(account_service, origins))
        app.include_router(
            create_complaints_router(
                account_service, connections, signing_secret.get_secret_value()
            )
        )
        app.include_router(create_contract_pdf_router(account_service, connections))
        app.include_router(
            create_communications_router(
                account_service, connections, signing_secret.get_secret_value()
            )
        )
        app.include_router(create_photo_router(account_service, connections))
        app.include_router(create_listing_submissions_router(account_service, connections))
        assert code_secrets is not None
        app.include_router(create_payment_router(account_service, connections, code_secrets))
        app.include_router(create_signatures_router(account_service, connections, code_secrets))
        app.include_router(
            create_review_router(account_service, connections, signing_secret.get_secret_value())
        )
        app.include_router(
            create_v1_bookings_router(
                account_service, connections, signing_secret.get_secret_value()
            )
        )
        app.include_router(
            create_catalog_router(
                account_service, connections, signing_secret.get_secret_value(), tariff_cache
            )
        )
        app.include_router(
            create_owner_listings_router(
                account_service, connections, signing_secret.get_secret_value()
            )
        )
    app.add_middleware(RequestContextMiddleware)
    app.add_exception_handler(Exception, server_error)

    async def api_error(request: Request, caught: Exception) -> Response:
        assert isinstance(caught, ApiProblemError)
        return await render_problem(request, caught)

    app.add_exception_handler(ApiProblemError, api_error)
    app.add_exception_handler(RequestValidationError, validation_error)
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
