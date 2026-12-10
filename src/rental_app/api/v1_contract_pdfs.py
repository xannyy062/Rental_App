"""Authenticated private PDF download and local job recovery."""

from collections.abc import Callable
from typing import Annotated, Literal
from uuid import UUID

from asyncpg import InterfaceError, PostgresError
from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from rental_app.accounts.api import read_account
from rental_app.accounts.service import AccountService
from rental_app.api.problems import ApiProblemError
from rental_app.bookings.v1_booking import Connections
from rental_app.contracts.pdf_jobs import PdfJobs, PdfNotFoundError, PdfWrongStateError
from rental_app.contracts.pdf_render import PdfKind


class RetryPdf(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: PdfKind


class QueuedPdf(BaseModel):
    id: UUID
    kind: PdfKind
    status: Literal["GENERATING"]


def create_contract_pdf_router(
    get_account_service: Callable[[], AccountService], connections: Connections
) -> APIRouter:
    router = APIRouter(prefix="/v1/bookings", tags=["bookings"])

    @router.get("/{id}/contract/pdf", response_class=Response)
    async def download_pdf(
        id: UUID, request: Request, kind: Annotated[PdfKind, Query()]
    ) -> Response:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                artifact = await PdfJobs(connection).download(id, actor.id, kind)
        except PdfNotFoundError:
            raise ApiProblemError("not-found") from None
        except PdfWrongStateError:
            raise ApiProblemError("pdf-state") from None
        except (PostgresError, InterfaceError, OSError, TimeoutError):
            raise ApiProblemError("unavailable") from None
        return Response(
            artifact,
            media_type="application/pdf",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="rental-contract-{kind.lower()}.pdf"',
            },
        )

    @router.post("/{id}/contract/pdf-generations", status_code=202)
    async def retry_pdf(
        id: UUID, request: Request, body: RetryPdf, response: Response
    ) -> QueuedPdf:
        actor = await read_account(request, get_account_service())
        try:
            async with connections() as connection:
                job = await PdfJobs(connection).retry(id, actor.id, body.kind)
        except PdfNotFoundError:
            raise ApiProblemError("not-found") from None
        except PdfWrongStateError:
            raise ApiProblemError("pdf-state") from None
        except (PostgresError, InterfaceError, OSError, TimeoutError):
            raise ApiProblemError("unavailable") from None
        response.headers["Location"] = f"/v1/bookings/{id}/contract"
        return QueuedPdf.model_validate(dict(job))

    return router
