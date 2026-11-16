from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.db.models.enums import ChangeSource, EventCategory
from app.schemas.common import OrmSchema


class ContextEventIn(BaseModel):
    event_id: uuid.UUID = Field(
        description="Client-generated UUID for exact-once deduplication across BLE and Wi-Fi (BR-F-04)."
    )
    event_type: str = Field(
        min_length=3,
        max_length=64,
        description=(
            "E.g. context.profile_switched, context.light_changed, "
            "context.presence_detected, context.presence_lost, context.touch_confirmed."
        ),
    )
    source: ChangeSource = Field(default=ChangeSource.DEVICE)
    occurred_at: datetime = Field(description="UTC timestamp when the event occurred (BR-F-04).")
    sequence_number: int | None = Field(default=None, ge=0)
    payload: dict[str, Any] = Field(default_factory=dict)


class ContextEventBatchIn(BaseModel):
    events: list[ContextEventIn] = Field(min_length=1, max_length=200)


class DomainEventResponse(OrmSchema):
    id: uuid.UUID
    user_id: uuid.UUID
    device_id: uuid.UUID | None
    category: EventCategory
    event_type: str
    source: ChangeSource
    sequence_number: int | None
    payload: dict[str, Any]
    occurred_at: datetime
    received_at: datetime
    archived_at: datetime | None


class ContextEventIngestionResponse(BaseModel):
    event: DomainEventResponse
    deduplicated: bool
    active_profile_id: uuid.UUID | None = None
    presence_inferred: bool | None = None


class ContextEventBatchResponse(BaseModel):
    total_received: int
    newly_stored: int
    deduplicated: int
    results: list[ContextEventIngestionResponse]
