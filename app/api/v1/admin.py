from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query

from app.api.deps import (
    get_admin_service,
    get_analytics_service,
    get_uow,
    require_admin,
)
from app.db.models.enums import DeviceStatus
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.admin import (
    AdminArchiveEventsResponse,
    AdminHealthResponse,
    AdminLlmUsageSummaryResponse,
    AdminUpdateUserTierRequest,
    AdminUserMetadataResponse,
)
from app.schemas.auth import UserPublic
from app.schemas.common import PaginatedResponse
from app.schemas.device import DeskDeviceResponse
from app.services.admin_service import AdminService
from app.services.analytics_service import AnalyticsService

router = APIRouter(prefix="/admin", tags=["Administration (No Private Task Access)"])


@router.get(
    "/health",
    response_model=AdminHealthResponse,
    summary="System health, DB status, device totals, and event/proposal queue overview",
)
async def admin_health(
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminHealthResponse:
    data = await admin_service.get_system_health(uow)
    return AdminHealthResponse(**data)


@router.get(
    "/users",
    response_model=PaginatedResponse[AdminUserMetadataResponse],
    summary="List user account metadata and quotas without access to private task contents",
)
async def admin_list_users(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> PaginatedResponse[AdminUserMetadataResponse]:
    items, total = await admin_service.list_users_metadata(uow, limit=limit, offset=offset)
    return PaginatedResponse[AdminUserMetadataResponse](
        items=[AdminUserMetadataResponse(**item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.patch(
    "/users/{user_id}/tier",
    response_model=UserPublic,
    summary="Update a user's subscription tier (Free/Pro) or active status",
)
async def admin_update_user_tier(
    user_id: uuid.UUID,
    body: AdminUpdateUserTierRequest,
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> UserPublic:
    user = await admin_service.update_user_tier(
        uow,
        user_id=user_id,
        subscription_tier=body.subscription_tier,
        is_active=body.is_active,
    )
    return UserPublic.model_validate(user)


@router.get(
    "/devices",
    response_model=PaginatedResponse[DeskDeviceResponse],
    summary="List registered ESP32 desk modules across the system",
)
async def admin_list_devices(
    device_status: DeviceStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> PaginatedResponse[DeskDeviceResponse]:
    items, total = await admin_service.list_devices(
        uow, status=device_status, limit=limit, offset=offset
    )
    return PaginatedResponse[DeskDeviceResponse](
        items=[DeskDeviceResponse.model_validate(d) for d in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/devices/{device_id}/block",
    response_model=DeskDeviceResponse,
    summary="Immediately block a compromised ESP32 desk module",
)
async def admin_block_device(
    device_id: uuid.UUID,
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> DeskDeviceResponse:
    device = await admin_service.block_device(uow, device_id=device_id)
    return DeskDeviceResponse.model_validate(device)


@router.get(
    "/llm-usage",
    response_model=AdminLlmUsageSummaryResponse,
    summary="Monitor LLM call volume, token counts, latency, and BO-5 cost budget ($0.30/active user)",
)
async def admin_llm_usage(
    days: int = Query(default=30, ge=1, le=365),
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminLlmUsageSummaryResponse:
    summary = await admin_service.get_llm_usage_summary(uow, days=days)
    return AdminLlmUsageSummaryResponse(**summary)


@router.post(
    "/events/archive",
    response_model=AdminArchiveEventsResponse,
    summary="Mark raw domain events older than 90 days as archived for cold Parquet storage (MF-7)",
)
async def admin_archive_events(
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    analytics_service: AnalyticsService = Depends(get_analytics_service),
) -> AdminArchiveEventsResponse:
    archived_count = await analytics_service.archive_expired_events(uow)
    return AdminArchiveEventsResponse(archived_events_count=archived_count)
