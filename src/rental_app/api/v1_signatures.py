"""Authenticated electronic demonstration signatures and masked status."""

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
from rental_app.bookings.ports import BookingStoreError
from rental_app.bookings.v1_booking import Connections
from rental_app.bookings.v1_history import BookingNotFoundError, WrongBookingStateError
from rental_app.contracts.signatures import CodeRateError, CodeSecrets, ContractSignatures


class SignatureCodeAccepted(BaseModel):
    delivery: Literal["QUEUED"] = "QUEUED"


class SignCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: UUID
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]


class SignatureReceipt(BaseModel):
    id: UUID
    signed_at: datetime
    side: Literal["tenant", "landlord"]


class Signatures(BaseModel):
    version_id: UUID
    items: list[SignatureReceipt]


def to_receipt(row: Record, tenant_id: UUID) -> SignatureReceipt:
    return SignatureReceipt(
        id=row["id"],
        signed_at=row["signed_at"],
        side="tenant" if row["account_id"] == tenant_id else "landlord",
    )


def create_signatures_router(
    get_account_service: Callable[[], AccountService],
    connections: Connections,
    secrets: CodeSecrets,
) -> APIRouter:
    router = APIRouter(prefix="/v1/bookings", tags=["bookings"])

    @router.post("/{id}/contract/signature-codes", status_code=202)
    async def request_new_code(id: UUID, request: Request) -> SignatureCodeAccepted:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                valid = await ContractSignatures(connection, secrets).reissue(id, actor.id)
        except BookingNotFoundError as exc:
            raise ApiProblemError("not-found") from exc
        except WrongBookingStateError as exc:
            raise ApiProblemError("booking-state") from exc
        except CodeRateError as exc:
            raise ApiProblemError("rate-limited", headers={"Retry-After": str(exc.delay)}) from exc
        except (BookingStoreError, PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if not valid:
            raise ApiProblemError("booking-state")
        return SignatureCodeAccepted()

    @router.post("/{id}/contract/signatures", status_code=201)
    async def sign_contract(
        id: UUID, body: SignCommand, request: Request, response: Response
    ) -> SignatureReceipt:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                service = ContractSignatures(connection, secrets)
                result = await service.sign(id, actor.id, body.version_id, body.code)
                if result.row is not None:
                    tenant_id = await connection.fetchval(
                        "SELECT tenant_id FROM bookings WHERE id=$1", id
                    )
        except BookingNotFoundError as exc:
            raise ApiProblemError("not-found") from exc
        except WrongBookingStateError as exc:
            raise ApiProblemError("booking-state") from exc
        except (BookingStoreError, PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        if result.outcome == "state":
            raise ApiProblemError("booking-state")
        if result.outcome == "attempt-limit":
            raise ApiProblemError("rate-limited")
        if result.row is None:
            raise ApiProblemError("invalid-signing-code")
        receipt = to_receipt(result.row, tenant_id)
        response.headers["Location"] = f"/v1/bookings/{id}/contract/signatures/{receipt.id}"
        return receipt

    async def read_both(id: UUID, request: Request) -> Signatures:
        actor = await read_account(request, get_account_service())
        try:
            async with (
                connections() as connection,
                connection.transaction(isolation="repeatable_read", readonly=True),
            ):
                version, rows = await ContractSignatures(connection, secrets).read(id, actor.id)
                tenant = await connection.fetchval("SELECT tenant_id FROM bookings WHERE id=$1", id)
        except BookingNotFoundError as exc:
            raise ApiProblemError("not-found") from exc
        except (PostgresError, InterfaceError, OSError, TimeoutError) as exc:
            raise ApiProblemError("unavailable") from exc
        return Signatures(version_id=version["id"], items=[to_receipt(row, tenant) for row in rows])

    @router.get("/{id}/contract/signatures")
    async def read_signatures(id: UUID, request: Request) -> Signatures:
        return await read_both(id, request)

    @router.get("/{id}/contract/signatures/{signature_id}")
    async def read_signature(id: UUID, signature_id: UUID, request: Request) -> SignatureReceipt:
        result = await read_both(id, request)
        for receipt in result.items:
            if receipt.id == signature_id:
                return receipt
        raise ApiProblemError("not-found")

    return router
