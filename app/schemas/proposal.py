from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.db.models.enums import ChangeSource, IntentType, ProposalStatus
from app.schemas.common import OrmSchema
from app.schemas.task import TaskResponse


class ChangeProposalResponse(OrmSchema):
    id: uuid.UUID
    user_id: uuid.UUID
    intent_id: uuid.UUID
    target_task_id: uuid.UUID | None
    target_task_version: int | None
    source: ChangeSource
    intent_type: IntentType
    original_request_text: str | None
    previous_payload: dict[str, Any] | None
    proposed_payload: dict[str, Any]
    applied_payload: dict[str, Any] | None
    field_confidences: dict[str, float]
    uncertain_fields: list[str]
    status: ProposalStatus
    decided_by_user_id: uuid.UUID | None
    decided_at: datetime | None
    decision_reason: str | None
    expires_at: datetime
    supersedes_proposal_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class ApproveProposalRequest(BaseModel):
    overrides: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional user edits to proposed fields prior to applying.",
    )
    confirmed_uncertain_fields: list[str] = Field(
        default_factory=list,
        description="Explicit confirmation of fields with confidence < 0.7 (BR-I-01).",
    )
    decision_reason: str | None = Field(default=None, max_length=500)


class RejectProposalRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ApproveProposalResponse(BaseModel):
    proposal: ChangeProposalResponse
    task: TaskResponse | None = None
    next_recurring_task: TaskResponse | None = None
