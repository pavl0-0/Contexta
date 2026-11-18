from __future__ import annotations

import uuid
from datetime import datetime, time
from typing import Any

from pydantic import BaseModel, Field

from app.db.models.enums import NotificationPolicy
from app.schemas.common import OrmSchema


class CreateProfileRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    color_hex: str = Field(default="#3B82F6", pattern=r"^#[0-9A-Fa-f]{6}$")
    physical_button_number: int | None = Field(default=None, ge=1, le=4)
    notification_policy: NotificationPolicy = Field(default=NotificationPolicy.NORMAL)
    quiet_hours_start: time | None = None
    quiet_hours_end: time | None = None
    working_hours_start: time | None = None
    working_hours_end: time | None = None
    filter_rules: dict[str, Any] = Field(default_factory=dict)
    ambient_behavior: dict[str, Any] = Field(default_factory=dict)


class UpdateProfileRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    color_hex: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    physical_button_number: int | None = Field(default=None, ge=1, le=4)
    notification_policy: NotificationPolicy | None = None
    quiet_hours_start: time | None = None
    quiet_hours_end: time | None = None
    working_hours_start: time | None = None
    working_hours_end: time | None = None
    filter_rules: dict[str, Any] | None = None
    ambient_behavior: dict[str, Any] | None = None


class ContextProfileResponse(OrmSchema):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    color_hex: str
    physical_button_number: int | None
    is_active: bool
    notification_policy: NotificationPolicy
    quiet_hours_start: time | None
    quiet_hours_end: time | None
    working_hours_start: time | None
    working_hours_end: time | None
    filter_rules: dict[str, Any]
    ambient_behavior: dict[str, Any]
    created_at: datetime
    updated_at: datetime
