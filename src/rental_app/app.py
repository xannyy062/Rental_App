from fastapi import FastAPI

from rental_app.api.system import router as system_router
from rental_app.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = get_settings() if settings is None else settings
    app = FastAPI(title="Rental App API", version=resolved_settings.app_version)

    def app_settings() -> Settings:
        return resolved_settings

    app.dependency_overrides[get_settings] = app_settings
    app.include_router(system_router)
    return app
