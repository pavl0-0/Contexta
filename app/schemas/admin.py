from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.models.enums import SubscriptionTier, UserRole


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
