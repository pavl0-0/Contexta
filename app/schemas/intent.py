from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.db.models.enums import ChangeSource, IntentStatus, IntentType, LlmCallStatus
from app.schemas.common import OrmSchema
from app.schemas.proposal import ChangeProposalResponse
from app.schemas.task import TaskResponse


class VoiceStructureRequest(BaseModel):
    transcript: str = Field(
        min_length=1,
        max_length=2000,
        description="On-device transcribed voice request text (no audio transmitted per BR-C-04).",
    )
    active_profile_id: uuid.UUID | None = None


class IntentResponse(OrmSchema):
    id: uuid.UUID
    user_id: uuid.UUID
    intent_type: IntentType
    source: ChangeSource
    raw_input: str | None
    structured_payload: dict[str, Any]
    target_task_id: uuid.UUID | None
    target_profile_id: uuid.UUID | None
    requires_approval: bool
    execution_status: IntentStatus
    error_message: str | None
    created_at: datetime


class VoiceStructureResponse(BaseModel):
    intent: IntentResponse
    proposal: ChangeProposalResponse
    llm_status: LlmCallStatus
    llm_model: str
    uncertain_fields: list[str]


class SubmitIntentRequest(BaseModel):
    intent_type: IntentType
    source: ChangeSource = ChangeSource.WEB
    raw_input: str | None = Field(default=None, max_length=2000)
    payload: dict[str, Any] = Field(default_factory=dict)
    target_task_id: uuid.UUID | None = None
    target_profile_id: uuid.UUID | None = None
    field_confidences: dict[str, float] = Field(default_factory=dict)


class SubmitIntentResponse(BaseModel):
    intent: IntentResponse
    proposal: ChangeProposalResponse | None = None
    task: TaskResponse | None = None
    active_profile_id: uuid.UUID | None = None
