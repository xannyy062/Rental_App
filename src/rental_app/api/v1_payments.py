"""Authenticated booking cancellation and transparent virtual payment receipts."""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from asyncpg import InterfaceError, PostgresError, Record
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from rental_app.accounts.api import read_account
from rental_app.accounts.service import AccountService
from rental_app.api.problems import ApiProblemError
from rental_app.api.v1_bookings import BookingChange
from rental_app.bookings.ports import BookingStoreError
from rental_app.bookings.v1_booking import Connections
from rental_app.bookings.v1_history import BookingNotFoundError, WrongBookingStateError
from rental_app.bookings.v1_payments import (
    BookingPayments,
    CancellationReasonRequiredError,
    TenantRequiredError,
)
from rental_app.contracts.signatures import CodeSecrets, ContractSignatures

type Operation = Literal[
    "HOLD", "REFUND", "PAYOUT", "COMMISSION", "REVERSE_PAYOUT", "REVERSE_COMMISSION"
]


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
        | None
    ) = None


class PaymentOperation(BaseModel):
    id: UUID
    operation: Operation
    amount: str
    currency: Literal["RUB"]
    created_at: datetime


class PaymentOperations(BaseModel):
    items: list[PaymentOperation]


class PaymentSummary(BaseModel):
    status: Literal["NOT_PAID", "HELD", "PAID_OUT", "REFUNDED"]
    hold: PaymentOperation | None
    payout: PaymentOperation | None
    refund: PaymentOperation | None


def to_operation(row: Record) -> PaymentOperation:
    return PaymentOperation(
        id=row["id"],
        operation=row["operation"],
        amount=format(row["amount"], ".2f"),
        currency=row["currency"],
        created_at=row["created_at"],
    )


def create_payment_router(
    get_account_service: Callable[[], AccountService],
    connections: Connections,
    secrets: CodeSecrets,
) -> APIRouter:
    router = APIRouter(prefix="/v1/bookings", tags=["bookings"])

    @router.post("/{id}/cancellation", status_code=201)
    async def cancel(
        id: UUID, request: Request, response: Response, body: CancelRequest | None = None
    ) -> BookingChange:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                outcome = await BookingPayments(connection).cancel(
                    id, actor.id, None if body is None else body.reason
                )
        except BookingNotFoundError as exc:
            raise ApiProblemError("not-found") from exc
        except WrongBookingStateError as exc:
            raise ApiProblemError("booking-state") from exc
        except CancellationReasonRequiredError as exc:
            raise ApiProblemError("validation") from exc
        except (BookingStoreError, PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if outcome.expired:
            raise ApiProblemError("booking-state")
        response.headers["Location"] = f"/v1/bookings/{id}/status-changes/{outcome.row['id']}"
        return BookingChange.model_validate(dict(outcome.row))

    @router.post("/{id}/payment", status_code=201)
    async def make_payment(id: UUID, request: Request, response: Response) -> PaymentOperation:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                outcome = await BookingPayments(connection).pay(
                    id, actor.id, ContractSignatures(connection, secrets).queue_initial_pair
                )
        except BookingNotFoundError as exc:
            raise ApiProblemError("not-found") from exc
        except TenantRequiredError as exc:
            raise ApiProblemError("forbidden") from exc
        except WrongBookingStateError as exc:
            raise ApiProblemError("booking-state") from exc
        except (BookingStoreError, PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if outcome.expired:
            raise ApiProblemError("booking-state")
        if outcome.repeated:
            response.status_code = 200
        response.headers["Location"] = f"/v1/bookings/{id}/payment"
        return to_operation(outcome.row)

    async def read_operations(
        id: UUID, request: Request, allow_moderation: bool = False
    ) -> list[PaymentOperation]:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                items = await BookingPayments(connection).operations(id, actor.id, allow_moderation)
        except BookingNotFoundError as exc:
            raise ApiProblemError("not-found") from exc
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        return [to_operation(row) for row in items]

    @router.get("/{id}/payment")
    async def payment_summary(id: UUID, request: Request) -> PaymentSummary:
        operations = {op.operation: op for op in await read_operations(id, request)}
        hold = operations.get("HOLD")
        payout = operations.get("PAYOUT")
        refund = operations.get("REFUND")
        status: Literal["NOT_PAID", "HELD", "PAID_OUT", "REFUNDED"]
        if refund is not None:
            status = "REFUNDED"
        elif payout is not None:
            status = "PAID_OUT"
        elif hold is not None:
            status = "HELD"
        else:
            status = "NOT_PAID"
        return PaymentSummary(status=status, hold=hold, payout=payout, refund=refund)

    @router.get("/{id}/payment/operations")
    async def payment_operations(id: UUID, request: Request) -> PaymentOperations:
        return PaymentOperations(items=await read_operations(id, request, allow_moderation=True))

    return router
