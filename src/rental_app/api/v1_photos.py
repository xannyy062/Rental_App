"""Private photo upload and owner-scoped metadata."""

import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from asyncpg import InterfaceError, PostgresError, Record
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from rental_app.accounts.api import read_account
from rental_app.accounts.service import AccountService
from rental_app.api.problems import ApiProblemError
from rental_app.bookings.v1_booking import Connections
from rental_app.catalog.photos import (
    FORMAT_BY_TYPE,
    SOURCE_LIMIT,
    InvalidPhotoError,
    PhotoFormatError,
    normalize,
)


class PhotoUpload(BaseModel):
    id: UUID
    content_type: Literal["image/jpeg"] = "image/jpeg"
    width: int
    height: int
    expires_at: datetime


def to_metadata(row: Record) -> PhotoUpload:
    return PhotoUpload(
        id=row["id"], width=row["width"], height=row["height"], expires_at=row["expires_at"]
    )


def create_photo_router(
    get_account_service: Callable[[], AccountService], connections: Connections
) -> APIRouter:
    router = APIRouter(prefix="/v1/uploads", tags=["catalog"])
    photo_slots = asyncio.Semaphore(2)

    async def active_actor(request: Request) -> UUID:
        actor = await read_account(request, get_account_service())
        if actor.status != "ACTIVE":
            raise ApiProblemError("forbidden")
        return actor.id

    @router.post("", status_code=201)
    async def upload_photo(request: Request, response: Response) -> PhotoUpload:
        actor_id = await active_actor(request)
        kind = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if kind not in FORMAT_BY_TYPE:
            raise ApiProblemError("photo-format")
        try:
            async with asyncio.timeout(15):
                await photo_slots.acquire()
        except TimeoutError as exc:
            raise ApiProblemError("unavailable") from exc
        try:
            body = bytearray()
            try:
                async with asyncio.timeout(15):
                    async for chunk in request.stream():
                        if len(chunk) > SOURCE_LIMIT - len(body):
                            raise ApiProblemError("photo-size")
                        body.extend(chunk)
            except TimeoutError as exc:
                raise ApiProblemError("upload-timeout") from exc
            try:
                jpeg, width, height = await asyncio.to_thread(normalize, bytes(body), kind)
            except PhotoFormatError as exc:
                raise ApiProblemError("photo-format") from exc
            except InvalidPhotoError as exc:
                raise ApiProblemError("validation") from exc
        finally:
            photo_slots.release()
        try:
            async with connections() as connection, connection.transaction():
                active_status = await connection.fetchval(
                    "SELECT status FROM accounts WHERE id = $1 FOR UPDATE", actor_id
                )
                if active_status != "ACTIVE":
                    raise ApiProblemError("forbidden")
                # Serialize per account, combine bounded cleanup with a rolling quota.
                await connection.execute(
                    "DELETE FROM photo_uploads WHERE owner_id = $1 "
                    "AND expires_at <= now() AND bound_listing_id IS NULL",
                    actor_id,
                )
                count = await connection.fetchval(
                    "SELECT count(*) FROM photo_uploads WHERE owner_id = $1 "
                    "AND bound_listing_id IS NULL",
                    actor_id,
                )
                if count >= 30:
                    raise ApiProblemError("rate-limited", headers={"Retry-After": "86400"})
                row = await connection.fetchrow(
                    """
                    INSERT INTO photo_uploads (id, owner_id, normalized_jpeg, width, height)
                    VALUES ($1, $2, $3, $4, $5)
                    RETURNING id, width, height, expires_at
                    """,
                    uuid4(),
                    actor_id,
                    jpeg,
                    width,
                    height,
                )
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        assert row is not None
        result = to_metadata(row)
        response.headers["Location"] = f"/v1/uploads/{result.id}"
        return result

    @router.get("/{id}")
    async def get_photo_upload(request: Request, id: UUID) -> PhotoUpload:
        actor_id = await active_actor(request)
        try:
            async with connections() as connection:
                row = await connection.fetchrow(
                    """
                    SELECT p.id, p.width, p.height, p.expires_at
                    FROM photo_uploads AS p JOIN accounts AS a ON a.id = p.owner_id
                    WHERE p.id = $1 AND p.owner_id = $2
                      AND (p.expires_at > now() OR p.bound_listing_id IS NOT NULL)
                      AND a.status = 'ACTIVE'
                    """,
                    id,
                    actor_id,
                )
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if row is None:
            raise ApiProblemError("not-found")
        return to_metadata(row)

    return router
