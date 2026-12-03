from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from rental_app.config import Settings, get_settings

router = APIRouter(tags=["system"])


class HealthResponse(BaseModel):
    status: Literal["ok"]


class VersionResponse(BaseModel):
    version: str
    environment: str


@router.get("/health", response_model=HealthResponse, summary="Check process liveness")
async def health() -> HealthResponse:
    """Report that the process is responding without checking external services."""
    return HealthResponse(status="ok")


@router.get("/version", response_model=VersionResponse, summary="Get application version")
async def version(settings: Annotated[Settings, Depends(get_settings)]) -> VersionResponse:
    """Return the version and environment of the running application."""
    return VersionResponse(version=settings.app_version, environment=settings.environment)
