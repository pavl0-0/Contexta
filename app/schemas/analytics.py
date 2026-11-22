from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel

from app.db.models.enums import AggregatePeriod
from app.schemas.common import OrmSchema


class RecalculateAggregatesRequest(BaseModel):
    period_type: AggregatePeriod = AggregatePeriod.DAILY
    period_start: date


class ExecutionAggregateResponse(OrmSchema):
    id: uuid.UUID
    user_id: uuid.UUID
    profile_id: uuid.UUID | None
    period_type: AggregatePeriod
    period_start: date
    period_end: date
    tasks_created: int
    tasks_completed: int
    tasks_with_deadline: int
    tasks_completed_on_time: int
    on_time_rate_pct: Decimal | None
    profile_duration_seconds: int
    proposals_total: int
    proposals_approved: int
    proposals_rejected: int
    avg_approval_seconds: float | None
    calculated_at: datetime
