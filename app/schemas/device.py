from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.models.enums import DeviceStatus
from app.schemas.common import OrmSchema


class CreatePairingCodeRequest(BaseModel):
    device_name: str = Field(default="Contexta Desk", min_length=1, max_length=100)


class PairingCodeResponse(BaseModel):
    code: str = Field(description="One-time 6-digit pairing code shown in mobile app.")
    device_name: str
    expires_at: datetime


class PairDeviceRequest(BaseModel):
    pairing_code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    hardware_uid: str = Field(min_length=3, max_length=64)
    firmware_version: str = Field(default="1.0.0", max_length=32)


class DeskDeviceResponse(OrmSchema):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    hardware_uid: str
    firmware_version: str
    token_scope: str
    status: DeviceStatus
    light_threshold_lux: float
    inactivity_timeout_minutes: int
    last_seq_num: int
    is_user_present: bool
    last_lux: float | None
    last_seen_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PairDeviceResponse(BaseModel):
    device: DeskDeviceResponse
    device_token: str = Field(
        description="Revocable device token scoped strictly to 'context:write' (BR-C-02). Shown once."
    )
    scope: str = "context:write"


class UpdateDeviceRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    light_threshold_lux: float | None = Field(default=None, ge=0.0, le=100000.0)
    inactivity_timeout_minutes: int | None = Field(default=None, ge=1, le=240)
