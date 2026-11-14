from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.auth import UserPublic


class UserMeResponse(BaseModel):
    user: UserPublic
    active_profile_id: uuid.UUID | None
    llm_used_this_month: int = Field(ge=0)
    llm_monthly_limit: int | None


class UserUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    locale: str | None = Field(default=None, pattern="^(uk|en)$")
    timezone: str | None = Field(default=None, max_length=64)
    transcript_retention_days: int | None = Field(default=None)


class GdprExportResponse(BaseModel):
    exported_at: str
    user: dict[str, Any]
    context_profiles: list[dict[str, Any]]
    desk_devices: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    intents: list[dict[str, Any]]
    change_proposals: list[dict[str, Any]]
    domain_events: list[dict[str, Any]]
    execution_aggregates: list[dict[str, Any]]
