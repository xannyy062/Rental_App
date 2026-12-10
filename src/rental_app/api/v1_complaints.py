"""Complaint reporting and reasoned moderation with stable, scoped projections."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from asyncpg import InterfaceError, PostgresError, Record
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from rental_app.accounts.api import read_account
from rental_app.accounts.service import AccountService
from rental_app.api.cursors import Cursors
from rental_app.api.problems import ApiProblemError
from rental_app.api.v1_catalog import Cursor, Limit
from rental_app.bookings.ports import BookingStoreError
from rental_app.bookings.v1_booking import Connections
from rental_app.bookings.v1_history import WrongBookingStateError
from rental_app.moderation.complaints import (
    Action,
    ComplaintRoleError,
    Complaints,
    ComplaintStateError,
    InvalidComplaintActionError,
    MissingComplaintError,
    Target,
)

type Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]


class ComplaintInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_type: Target
    target_id: UUID
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ReasonInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Reason


class DecisionInput(ReasonInput):
    action: Action


class ModerationDecision(BaseModel):
    id: UUID
    action: Action
    reason: str
    created_at: datetime


class PermissionDecision(BaseModel):
    id: UUID
    outcome: Literal["UNBLOCK", "ALLOW_RESTORE"]
    reason: str
    created_at: datetime


class Complaint(BaseModel):
    id: UUID
    target_type: Target
    target_id: UUID
    status: Literal["OPEN", "RESOLVED"]
    reason: str
    created_at: datetime
    decision: ModerationDecision | None


class ComplaintPage(BaseModel):
    items: list[Complaint]
    next_cursor: str | None


def to_complaint(row: Record) -> Complaint:
    kind: Target
    for kind in ("booking", "listing", "account"):
        target = row[f"{kind}_id"]
        if target is not None:
            decision = (
                None
                if row["decision_id"] is None
                else ModerationDecision(
                    id=row["decision_id"],
                    action=row["action"],
                    reason=row["decision_reason"],
                    created_at=row["decided_at"],
                )
            )
            return Complaint(
                id=row["id"],
                target_type=kind,
                target_id=target,
                status="OPEN" if decision is None else "RESOLVED",
                reason=row["reason"],
                created_at=row["created_at"],
                decision=decision,
            )
    raise RuntimeError("Complaint target missing")


@contextmanager
def failure_mapping() -> Iterator[None]:
    try:
        yield
    except MissingComplaintError as exc:
        raise ApiProblemError("not-found") from exc
    except ComplaintRoleError as exc:
        raise ApiProblemError("forbidden") from exc
    except (ComplaintStateError, WrongBookingStateError) as exc:
        raise ApiProblemError("moderation-state") from exc
    except InvalidComplaintActionError as exc:
        raise ApiProblemError("validation") from exc
    except (BookingStoreError, PostgresError, InterfaceError, OSError, TimeoutError) as exc:
        raise ApiProblemError("unavailable") from exc


def create_complaints_router(
    get_account_service: Callable[[], AccountService], connections: Connections, secret: str
) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["moderation"])
    cursors = Cursors(secret)

    @router.post("/complaints", status_code=201)
    async def submit_complaint(
        body: ComplaintInput, request: Request, response: Response
    ) -> Complaint:
        actor = await read_account(request, get_account_service())
        with failure_mapping():
            async with connections() as connection:
                row = await Complaints(connection).create(
                    actor.id, body.target_type, body.target_id, body.reason
                )
        response.headers["Location"] = f"/v1/complaints/{row['id']}"
        return to_complaint(row)

    async def queue(
        request: Request, moderation: bool, limit: int, cursor: str | None
    ) -> ComplaintPage:
        actor = await read_account(request, get_account_service())
        scope = f"complaints:{actor.id}:{moderation}"
        position = None if cursor is None else cursors.read(scope, cursor)
        with failure_mapping():
            async with connections() as connection:
                rows = await Complaints(connection).queue(actor.id, moderation, position, limit + 1)
        next_cursor = (
            cursors.issue(scope, rows[limit - 1]["created_at"], rows[limit - 1]["id"])
            if len(rows) > limit
            else None
        )
        return ComplaintPage(
            items=[to_complaint(row) for row in rows[:limit]], next_cursor=next_cursor
        )

    @router.get("/complaints")
    async def my_complaints(
        request: Request, limit: Limit = 20, cursor: Cursor = None
    ) -> ComplaintPage:
        return await queue(request, False, limit, cursor)

    @router.get("/moderation/complaints")
    async def complaint_queue(
        request: Request, limit: Limit = 20, cursor: Cursor = None
    ) -> ComplaintPage:
        return await queue(request, True, limit, cursor)

    @router.get("/complaints/{id}")
    async def complaint_detail(id: UUID, request: Request) -> Complaint:
        actor = await read_account(request, get_account_service())
        with failure_mapping():
            async with connections() as connection:
                row = await Complaints(connection).read(id, actor.id)
        return to_complaint(row)

    @router.post("/complaints/{id}/decision", status_code=201)
    async def decide_complaint(
        id: UUID, body: DecisionInput, request: Request, response: Response
    ) -> ModerationDecision:
        actor = await read_account(request, get_account_service())
        with failure_mapping():
            async with connections() as connection:
                row = await Complaints(connection).decide(id, actor.id, body.action, body.reason)
        response.headers["Location"] = f"/v1/complaints/{id}/decision"
        return ModerationDecision.model_validate(dict(row))

    @router.get("/complaints/{id}/decision")
    async def decision_detail(id: UUID, request: Request) -> ModerationDecision:
        result = await complaint_detail(id, request)
        if result.decision is None:
            raise ApiProblemError("not-found")
        return result.decision

    @router.post("/listings/{id}/restoration-permissions", status_code=201)
    async def allow_restoration(
        id: UUID, body: ReasonInput, request: Request, response: Response
    ) -> PermissionDecision:
        actor = await read_account(request, get_account_service())
        with failure_mapping():
            async with connections() as connection:
                row = await Complaints(connection).permit_listing(id, actor.id, body.reason)
        response.headers["Location"] = f"/v1/listings/{id}/restoration-permissions/{row['id']}"
        return PermissionDecision.model_validate(dict(row))

    @router.post("/accounts/{id}/unblocking-decisions", status_code=201)
    async def unblock_account(
        id: UUID, body: ReasonInput, request: Request, response: Response
    ) -> PermissionDecision:
        actor = await read_account(request, get_account_service())
        with failure_mapping():
            async with connections() as connection:
                row = await Complaints(connection).unblock(id, actor.id, body.reason)
        response.headers["Location"] = f"/v1/accounts/{id}/unblocking-decisions/{row['id']}"
        return PermissionDecision.model_validate(dict(row))

    async def read_permission(
        id: UUID, decision_id: UUID, request: Request, kind: Literal["listing", "account"]
    ) -> PermissionDecision:
        actor = await read_account(request, get_account_service())
        with failure_mapping():
            async with connections() as connection:
                row = await Complaints(connection).permission(kind, id, decision_id, actor.id)
        return PermissionDecision.model_validate(dict(row))

    @router.get("/listings/{id}/restoration-permissions/{decision_id}")
    async def restoration_detail(
        id: UUID, decision_id: UUID, request: Request
    ) -> PermissionDecision:
        return await read_permission(id, decision_id, request, "listing")

    @router.get("/accounts/{id}/unblocking-decisions/{decision_id}")
    async def unblocking_detail(
        id: UUID, decision_id: UUID, request: Request
    ) -> PermissionDecision:
        return await read_permission(id, decision_id, request, "account")

    return router
