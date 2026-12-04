from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development")
    app_debug: bool = Field(default=False)
    app_name: str = Field(default="Contexta API")
    app_version: str = Field(default="1.0.0")

    database_url: str = Field(
        default="postgresql+asyncpg://contexta:contexta_secret_2026@localhost:5439/contexta"
    )
    test_database_url: str = Field(
        default="postgresql+asyncpg://contexta:contexta_secret_2026@localhost:5439/contexta_test"
    )
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=20, ge=0)

    jwt_secret_key: str = Field(
        default="contexta-dev-secret-key-must-be-at-least-32-bytes-2026"
    )
    jwt_algorithm: str = Field(default="HS256")
    access_token_expire_minutes: int = Field(default=15, ge=1)
    refresh_token_expire_days: int = Field(default=30, ge=1)
    pairing_code_expire_minutes: int = Field(default=10, ge=1)

    google_client_id: str = Field(default="")
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-3.5-flash-lite")
    llm_timeout_seconds: float = Field(default=10.0, gt=0)

    # Business-rule parameters from Vision and Scope v1.0
    llm_confidence_threshold: float = Field(default=0.7, ge=0.0, le=1.0)
    proposal_ttl_hours: int = Field(default=24, ge=1)
    free_max_profiles: int = Field(default=2, ge=1)
    free_monthly_llm_quota: int = Field(default=30, ge=1)
    max_devices_per_user: int = Field(default=3, ge=1)
    event_archive_days: int = Field(default=90, ge=1)
    monthly_cost_budget_per_user_usd: float = Field(default=0.30, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
