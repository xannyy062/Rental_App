"""Authenticated conversation, message and in-app notification HTTP routes."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from asyncpg import InterfaceError, PostgresError, Record
from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints, TypeAdapter, field_validator

from rental_app.accounts.api import read_account
from rental_app.accounts.service import AccountService
from rental_app.api.cursors import Cursors
from rental_app.api.problems import ApiProblemError
from rental_app.bookings.v1_booking import Connections
from rental_app.communications.postgres import (
    CommunicationBlockedError,
    CommunicationConflictError,
    CommunicationMissingError,
    CommunicationReplayError,
    Communications,
)

Limit = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[str | None, Query(min_length=1, max_length=256)]


class OpenConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    listing_id: UUID


class SendMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_key: UUID
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

    @field_validator("body")
    @classmethod
    def reject_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Null characters are not allowed")
        return value


class Conversation(BaseModel):
    id: UUID
    listing_id: UUID
    tenant_id: UUID
    landlord_id: UUID
    created_at: datetime
    last_message_at: datetime | None


class Message(BaseModel):
    id: UUID
    sender_id: UUID
    body: str
    created_at: datetime


class ChatNotification(BaseModel):
    id: UUID
    kind: Literal["CHAT_MESSAGE"] = "CHAT_MESSAGE"
    conversation_id: UUID
    message_id: UUID
    created_at: datetime


class BookingNotification(BaseModel):
    id: UUID
    kind: Literal["BOOKING_CONFIRMED", "BOOKING_WITHDRAWN"]
    booking_id: UUID
    created_at: datetime


Notification = ChatNotification | BookingNotification
notification_schema: TypeAdapter[Notification] = TypeAdapter(Notification)


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


def create_communications_router(
    get_account_service: Callable[[], AccountService], connections: Connections, secret: str
) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["communications"])
    cursors = Cursors(secret)

    async def identify(request: Request) -> UUID:
        return (await read_account(request, get_account_service())).id

    @asynccontextmanager
    async def adapter() -> AsyncIterator[Communications]:
        try:
            async with connections() as connection:
                yield Communications(connection)
        except CommunicationMissingError as error:
            raise ApiProblemError("not-found") from error
        except CommunicationBlockedError as error:
            raise ApiProblemError("forbidden") from error
        except CommunicationConflictError as error:
            raise ApiProblemError("communication-conflict") from error
        except CommunicationReplayError as error:
            raise ApiProblemError("idempotency-payload-mismatch") from error
        except (PostgresError, InterfaceError, OSError, TimeoutError) as error:
            raise ApiProblemError("unavailable") from error

    def page_next(rows: list[Record], scope: str, limit: int) -> str | None:
        if len(rows) <= limit:
            return None
        row = rows[limit - 1]
        return cursors.issue(scope, row["created_at"], row["id"])

    @router.post("/conversations", status_code=201)
    async def open_conversation(
        request: Request, response: Response, body: OpenConversation
    ) -> Conversation:
        actor = await identify(request)
        async with adapter() as store:
            row, created = await store.open(actor, body.listing_id)
        response.status_code = 201 if created else 200
        response.headers["Location"] = f"/v1/conversations/{row['id']}"
        return Conversation.model_validate(dict(row))

    @router.get("/conversations")
    async def list_conversations(
        request: Request, limit: Limit = 20, cursor: Cursor = None
    ) -> Page[Conversation]:
        actor = await identify(request)
        scope = f"conversations:{actor}"
        stamp, key = (None, None) if cursor is None else cursors.read(scope, cursor)
        async with adapter() as store:
            rows = await store.conversations(actor, stamp, key, limit + 1)
        return Page(
            items=[Conversation.model_validate(dict(row)) for row in rows[:limit]],
            next_cursor=page_next(rows, scope, limit),
        )

    @router.get("/conversations/{id}")
    async def get_conversation(request: Request, id: UUID) -> Conversation:
        actor = await identify(request)
        async with adapter() as store:
            result = await store.conversation(actor, id)
        return Conversation.model_validate(dict(result))

    @router.post("/conversations/{id}/messages", status_code=201)
    async def send_message(
        request: Request, response: Response, id: UUID, body: SendMessage
    ) -> Message:
        actor = await identify(request)
        async with adapter() as store:
            row, created = await store.send(actor, id, body.client_key, body.body)
        response.status_code = 201 if created else 200
        response.headers["Location"] = f"/v1/conversations/{id}/messages/{row['id']}"
        return Message.model_validate(dict(row))

    @router.get("/conversations/{id}/messages")
    async def list_messages(
        request: Request, id: UUID, limit: Limit = 20, cursor: Cursor = None
    ) -> Page[Message]:
        actor = await identify(request)
        scope = f"messages:{actor}:{id}"
        stamp, key = (None, None) if cursor is None else cursors.read(scope, cursor)
        async with adapter() as store:
            rows = await store.messages(actor, id, stamp, key, limit + 1)
        return Page(
            items=[Message.model_validate(dict(row)) for row in rows[:limit]],
            next_cursor=page_next(rows, scope, limit),
        )

    @router.get("/conversations/{id}/messages/{message_id}")
    async def get_message(request: Request, id: UUID, message_id: UUID) -> Message:
        actor = await identify(request)
        async with adapter() as store:
            row = await store.message(actor, id, message_id)
        return Message.model_validate(dict(row))

    @router.get("/notifications")
    async def list_notifications(
        request: Request, limit: Limit = 20, cursor: Cursor = None
    ) -> Page[Notification]:
        actor = await identify(request)
        scope = f"notifications:{actor}"
        stamp, key = (None, None) if cursor is None else cursors.read(scope, cursor)
        async with adapter() as store:
            rows = await store.notifications(actor, stamp, key, limit + 1)
        return Page(
            items=[notification_schema.validate_python(dict(row)) for row in rows[:limit]],
            next_cursor=page_next(rows, scope, limit),
        )

    @router.get("/notifications/{id}")
    async def get_notification(request: Request, id: UUID) -> Notification:
        actor = await identify(request)
        async with adapter() as store:
            row = await store.notification(actor, id)
        return notification_schema.validate_python(dict(row))

    return router
