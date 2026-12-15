from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_SMTP_ATTEMPTS = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    database_url: PostgresDsn
    port: Annotated[int, Field(ge=1, le=65535)] = 8080
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    environment: Literal["development", "test", "production"] = "development"
    booking_store: Literal["memory", "postgres"] = "memory"
    app_version: str = "0.0.0-dev"
    jwt_signing_secret: SecretStr | None = None
    catalog_valkey_url: RedisDsn | None = None
    catalog_cache_ttl_seconds: Annotated[int, Field(ge=1, le=60)] = 5
    rabbitmq_url: SecretStr | None = None
    smtp_host: str = "mailpit"
    smtp_port: Annotated[int, Field(ge=1, le=65535)] = 1025
    smtp_max_attempts: Annotated[int, Field(ge=1, le=MAX_SMTP_ATTEMPTS)] = MAX_SMTP_ATTEMPTS
    local_pdf_worker_enabled: bool = False
    local_pdf_font_path: Path | None = None
    local_demo_code_spool: Path | None = None
    local_booking_lifecycle_enabled: bool = False
    auth_allowed_origins: tuple[str, ...] = ("http://localhost:8080",)

    @field_validator("jwt_signing_secret")
    @classmethod
    def validate_jwt_secret(cls, secret: SecretStr | None) -> SecretStr | None:
        if secret is not None and len(secret.get_secret_value().encode()) < 32:
            raise ValueError("JWT signing secret must be at least 32 bytes")
        return secret

    @field_validator("auth_allowed_origins")
    @classmethod
    def validate_auth_origins(cls, origins: tuple[str, ...]) -> tuple[str, ...]:
        from urllib.parse import urlsplit

        for origin in origins:
            split = urlsplit(origin)
            if (
                split.scheme not in {"https", "http"}
                or not split.hostname
                or split.username
                or split.password
                or split.path
                or split.query
                or split.fragment
                or "*" in origin
            ):
                raise ValueError("Authentication origins must be explicit HTTP(S) origins")
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()
