from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.db.models.enums import LlmCallStatus, SubscriptionTier, UserRole
from app.schemas.common import OrmSchema


class AdminHealthResponse(BaseModel):
    status: str
    database_connected: bool
    users_total: int
    devices_by_status: dict[str, int]
    events_total: int
    pending_proposals_total: int
    llm_model: str
    llm_configured: bool
    checked_at: datetime


class AdminUserMetadataResponse(BaseModel):
    """Non-private user metadata strictly excluding task content (Vision & Scope Section 3.1)."""

    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    subscription_tier: SubscriptionTier
    is_active: bool
    locale: str
    timezone: str
    device_count: int
    llm_calls_this_month: int
    created_at: datetime


class AdminUpdateUserTierRequest(BaseModel):
    subscription_tier: SubscriptionTier | None = None
    is_active: bool | None = None
    reason: str | None = Field(default=None, max_length=500)


class AdminUpdateUserRoleRequest(BaseModel):
    role: UserRole
    reason: str | None = Field(default=None, max_length=500)


class AdminActionReasonRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class AdminForceLogoutResponse(BaseModel):
    user_id: uuid.UUID
    revoked_sessions: int = Field(ge=0)


class AdminSystemSettingResponse(BaseModel):
    key: str
    value: int | float | bool | str
    default_value: int | float | bool | str
    is_overridden: bool
    value_type: str
    min_value: float
    max_value: float
    description: str
    updated_by_user_id: uuid.UUID | None = None
    updated_at: datetime | None = None


class AdminUpdateSystemSettingRequest(BaseModel):
    value: int | float | bool | str
    reason: str | None = Field(default=None, max_length=500)


class AdminAuditLogResponse(OrmSchema):
    id: uuid.UUID
    admin_user_id: uuid.UUID | None
    action: str
    target_type: str
    target_id: str
    old_value: dict[str, Any] | None
    new_value: dict[str, Any] | None
    reason: str | None
    request_id: str | None
    created_at: datetime


class AdminTopEventTypeItem(BaseModel):
    event_type: str
    count: int = Field(ge=0)


class AdminActivitySummaryResponse(BaseModel):
    window_days: int
    since: datetime
    total_events: int = Field(ge=0)
    active_users_count: int = Field(ge=0)
    active_devices_count: int = Field(ge=0)
    events_by_category: dict[str, int]
    top_event_types: list[AdminTopEventTypeItem]
    intents_by_source: dict[str, int]
    intents_by_status: dict[str, int]
    proposals_by_status: dict[str, int]
    proposal_approval_rate_pct: float | None = None
    proposal_conflict_rate_pct: float | None = None
    proposal_expiration_rate_pct: float | None = None


class AdminLlmLogItemResponse(OrmSchema):
    id: uuid.UUID
    user_id: uuid.UUID
    intent_id: uuid.UUID | None
    provider: str
    model_name: str
    prompt_version: str
    status: LlmCallStatus
    input_tokens: int
    output_tokens: int
    latency_ms: int
    estimated_cost_usd: float
    created_at: datetime


class AdminMaintenanceRunRequest(BaseModel):
    jobs: list[str] = Field(
        default_factory=lambda: ["all"],
        min_length=1,
        description="Jobs to execute: expire_proposals, scrub_transcripts, archive_events, recalculate_aggregates, or all.",
    )
    target_date: date | None = None


class AdminMaintenanceRunResponse(BaseModel):
    executed_jobs: list[str]
    expired_proposals_count: int = Field(ge=0)
    scrubbed_intents_count: int = Field(ge=0)
    scrubbed_proposals_count: int = Field(ge=0)
    archived_events_count: int = Field(ge=0)
    recalculated_users_count: int = Field(ge=0)
    recalculated_aggregates_count: int = Field(ge=0)
    executed_at: datetime


class AdminLlmUsageSummaryResponse(BaseModel):
    window_days: int
    total_calls: int
    active_users: int
    total_input_tokens: int
    total_output_tokens: int
    total_estimated_cost_usd: float
    cost_per_active_user_usd: float
    avg_latency_ms: float
    bo5_budget_per_user_usd: float
    within_bo5_budget: bool


class AdminArchiveEventsResponse(BaseModel):
    archived_events_count: int = Field(ge=0)
