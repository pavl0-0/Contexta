from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_analytics_service, get_current_user, get_uow
from app.db.models.enums import AggregatePeriod
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.analytics import ExecutionAggregateResponse, RecalculateAggregatesRequest
from app.services.analytics_service import AnalyticsService

router = APIRouter(prefix="/analytics", tags=["Analytics & Batch Aggregates"])


@router.get(
    "/aggregates",
    response_model=list[ExecutionAggregateResponse],
    summary="Retrieve daily/weekly execution aggregates per profile and overall (MF-7, MF-13, BR-COMP-02..03)",
)
async def list_aggregates(
    period_type: AggregatePeriod | None = Query(default=None),
    profile_id: uuid.UUID | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    analytics_service: AnalyticsService = Depends(get_analytics_service),
) -> list[ExecutionAggregateResponse]:
    items = await analytics_service.list_aggregates(
        uow,
        user_id=current_user.id,
        period_type=period_type,
        profile_id=profile_id,
        from_date=from_date,
        to_date=to_date,
    )
    return [ExecutionAggregateResponse.model_validate(a) for a in items]


@router.post(
    "/recalculate",
    response_model=list[ExecutionAggregateResponse],
    summary="Recalculate daily or weekly execution aggregates for a specified period (MF-7)",
)
async def recalculate_aggregates(
    body: RecalculateAggregatesRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    analytics_service: AnalyticsService = Depends(get_analytics_service),
) -> list[ExecutionAggregateResponse]:
    saved = await analytics_service.recalculate_period(
        uow,
        user_id=current_user.id,
        period_type=body.period_type,
        period_start=body.period_start,
    )
    return [ExecutionAggregateResponse.model_validate(a) for a in saved]
