"""Authenticated account and session HTTP operations."""

from collections.abc import Callable
from math import ceil
from time import monotonic
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, StringConstraints

from rental_app.accounts.ports import Account, AccountStoreError, DuplicateEmailError
from rental_app.accounts.security import ACCESS_SECONDS, REFRESH_SECONDS, InvalidCredentialError
from rental_app.accounts.service import AccountService, Session
from rental_app.api.problems import ApiProblemError

COOKIE_NAME = "rental_refresh"
COOKIE_PATH = "/v1/auth"


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    phone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=32)]
    display_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    password: Annotated[str, StringConstraints(min_length=12, max_length=128)]


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: Annotated[str, StringConstraints(max_length=128)]


class AccountResponse(BaseModel):
    id: UUID
    email: str
    phone: str
    display_name: str
    status: Literal["ACTIVE", "BLOCKED"]
    is_moderator: bool

    @classmethod
    def from_account(cls, account: Account) -> Self:
        return cls(
            id=account.id,
            email=account.email,
            phone=account.phone,
            display_name=account.display_name,
            status=account.status,
            is_moderator=account.is_moderator,
        )


class AccessResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: Literal[900] = ACCESS_SECONDS


class Limit:
    """One bounded, per-process, fixed-window limit for educational auth."""

    def __init__(self) -> None:
        self._reset = monotonic() + 60
        self._counts: dict[str, int] = {}

    def check(self, key: str) -> None:
        now = monotonic()
        if now >= self._reset:
            self._counts.clear()
            self._reset = now + 60
        if self._counts.get(key, 0) >= 10 or (
            len(self._counts) >= 1024 and key not in self._counts
        ):
            retry = str(ceil(self._reset - now))
            raise ApiProblemError("rate-limited", headers={"Retry-After": retry})
        self._counts[key] = self._counts.get(key, 0) + 1


def write_session(response: Response, session: Session) -> AccessResponse:
    response.set_cookie(
        COOKIE_NAME,
        session.refresh,
        max_age=REFRESH_SECONDS,
        path=COOKIE_PATH,
        httponly=True,
        secure=True,
        samesite="strict",
    )
    return AccessResponse(access_token=session.access)


def check_origin(request: Request, allowed_origins: frozenset[str], *, required: bool) -> None:
    origin = request.headers.getlist("Origin")
    if not origin and not required:
        return
    if len(origin) != 1 or origin[0] not in allowed_origins:
        raise ApiProblemError("origin")


def read_refresh(request: Request, allowed_origins: frozenset[str]) -> str:
    check_origin(request, allowed_origins, required=True)
    value = request.cookies.get(COOKIE_NAME)
    if not value or len(value) > 4096:
        raise ApiProblemError("credentials")
    return value


async def read_account(request: Request, service: AccountService) -> Account:
    authorization = request.headers.getlist("Authorization")
    challenge = {"WWW-Authenticate": "Bearer"}
    if len(authorization) != 1:
        raise ApiProblemError("credentials", headers=challenge)
    prefix, _, token = authorization[0].partition(" ")
    if prefix.casefold() != "bearer" or not token or len(token) > 4096:
        raise ApiProblemError("credentials", headers=challenge)
    try:
        return await service.authenticate(token)
    except InvalidCredentialError:
        raise ApiProblemError("credentials", headers=challenge) from None
    except AccountStoreError:
        raise ApiProblemError("unavailable") from None


def create_accounts_router(
    get_service: Callable[[], AccountService], allowed_origins: frozenset[str]
) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["accounts"])
    limit = Limit()
    registrations = Limit()

    @router.post("/accounts", status_code=201)
    async def register(data: Registration, request: Request, response: Response) -> AccountResponse:
        registrations.check(request.client.host if request.client else "unknown")
        try:
            account = await get_service().register(
                data.email, data.phone, data.display_name, data.password
            )
        except DuplicateEmailError:
            raise ApiProblemError("duplicate-email") from None
        except AccountStoreError:
            raise ApiProblemError("unavailable") from None
        response.headers["Location"] = "/v1/accounts/me"
        return AccountResponse.from_account(account)

    @router.get("/accounts/me")
    async def my_account(request: Request) -> AccountResponse:
        return AccountResponse.from_account(await read_account(request, get_service()))

    @router.post("/auth/token")
    async def login(data: Login, request: Request, response: Response) -> AccessResponse:
        check_origin(request, allowed_origins, required=False)
        limit.check(request.client.host if request.client else "unknown")
        try:
            return write_session(response, await get_service().login(data.email, data.password))
        except InvalidCredentialError:
            raise ApiProblemError("credentials") from None
        except AccountStoreError:
            raise ApiProblemError("unavailable") from None

    @router.post("/auth/refresh")
    async def refresh(request: Request, response: Response) -> AccessResponse:
        limit.check(request.client.host if request.client else "unknown")
        token = read_refresh(request, allowed_origins)
        try:
            session = await get_service().refresh(token, request.headers.get("X-Expected-Account"))
            return write_session(response, session)
        except InvalidCredentialError:
            raise ApiProblemError("credentials") from None
        except AccountStoreError:
            raise ApiProblemError("unavailable") from None

    @router.delete("/auth/session", status_code=204)
    async def logout(request: Request) -> Response:
        token = read_refresh(request, allowed_origins)
        try:
            await get_service().logout(token, request.headers.get("X-Expected-Account"))
        except InvalidCredentialError:
            raise ApiProblemError("credentials") from None
        except AccountStoreError:
            raise ApiProblemError("unavailable") from None
        response = Response(status_code=204)
        response.delete_cookie(
            COOKIE_NAME, path=COOKIE_PATH, httponly=True, secure=True, samesite="strict"
        )
        return response

    return router
