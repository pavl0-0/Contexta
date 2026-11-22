from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.db.models.enums import IntentType


class SyncOperationItem(BaseModel):
    operation_id: uuid.UUID
    intent_type: IntentType
    task_id: uuid.UUID | None = None
    base_version: int | None = Field(default=None, ge=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    client_timestamp: datetime
    client_sequence: int = Field(default=0, ge=0)


class SyncOutboxRequest(BaseModel):
    operations: list[SyncOperationItem] = Field(min_length=1, max_length=200)


class SyncOperationResultItem(BaseModel):
    operation_id: uuid.UUID
    status: str
    task_id: uuid.UUID | None = None
    new_version: int | None = None
    proposal_id: uuid.UUID | None = None
    detail: str | None = None


class SyncOutboxResponse(BaseModel):
    processed: int
    applied: int
    conflicts: int
    results: list[SyncOperationResultItem]
