from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import (
    get_admin_service,
    get_analytics_service,
    get_maintenance_service,
    get_system_settings_service,
    get_uow,
    require_admin,
)
from app.db.models.enums import DeviceStatus, LlmCallStatus
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.admin import (
    AdminActionReasonRequest,
    AdminActivitySummaryResponse,
    AdminArchiveEventsResponse,
    AdminAuditLogResponse,
    AdminForceLogoutResponse,
    AdminHealthResponse,
    AdminLlmLogItemResponse,
    AdminLlmUsageSummaryResponse,
    AdminMaintenanceRunRequest,
    AdminMaintenanceRunResponse,
    AdminSystemSettingResponse,
    AdminTopEventTypeItem,
    AdminUpdateSystemSettingRequest,
    AdminUpdateUserRoleRequest,
    AdminUpdateUserTierRequest,
    AdminUserMetadataResponse,
)
from app.schemas.auth import UserPublic
from app.schemas.common import PaginatedResponse
from app.schemas.device import DeskDeviceResponse
from app.services.admin_service import AdminService
from app.services.analytics_service import AnalyticsService
from app.services.maintenance_service import MaintenanceService
from app.services.system_settings_service import SystemSettingsService

router = APIRouter(prefix="/admin", tags=["Administration (No Private Task Access)"])


def _req_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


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
    summary="Update a user's subscription tier (Free/Pro) or active status with audit logging",
)
async def admin_update_user_tier(
    user_id: uuid.UUID,
    body: AdminUpdateUserTierRequest,
    request: Request,
    admin_user: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> UserPublic:
    user = await admin_service.update_user_tier(
        uow,
        user_id=user_id,
        subscription_tier=body.subscription_tier,
        is_active=body.is_active,
        admin_user_id=admin_user.id,
        reason=body.reason,
        request_id=_req_id(request),
    )
    return UserPublic.model_validate(user)


@router.patch(
    "/users/{user_id}/role",
    response_model=UserPublic,
    summary="Update a user's RBAC role with anti-self-demotion and last-admin protection",
)
async def admin_update_user_role(
    user_id: uuid.UUID,
    body: AdminUpdateUserRoleRequest,
    request: Request,
    admin_user: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> UserPublic:
    user = await admin_service.update_user_role(
        uow,
        target_user_id=user_id,
        new_role=body.role,
        admin_user_id=admin_user.id,
        reason=body.reason,
        request_id=_req_id(request),
    )
    return UserPublic.model_validate(user)


@router.post(
    "/users/{user_id}/force-logout",
    response_model=AdminForceLogoutResponse,
    summary="Revoke all active refresh sessions for a user account",
)
async def admin_force_logout_user(
    user_id: uuid.UUID,
    request: Request,
    body: AdminActionReasonRequest | None = None,
    admin_user: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminForceLogoutResponse:
    revoked = await admin_service.force_logout_user(
        uow,
        target_user_id=user_id,
        admin_user_id=admin_user.id,
        reason=body.reason if body else None,
        request_id=_req_id(request),
    )
    return AdminForceLogoutResponse(user_id=user_id, revoked_sessions=revoked)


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
    summary="Immediately block a compromised ESP32 desk module with audit logging",
)
async def admin_block_device(
    device_id: uuid.UUID,
    request: Request,
    body: AdminActionReasonRequest | None = None,
    admin_user: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> DeskDeviceResponse:
    device = await admin_service.block_device(
        uow,
        device_id=device_id,
        admin_user_id=admin_user.id,
        reason=body.reason if body else None,
        request_id=_req_id(request),
    )
    return DeskDeviceResponse.model_validate(device)


@router.post(
    "/devices/{device_id}/unblock",
    response_model=DeskDeviceResponse,
    summary="Restore a blocked ESP32 desk module to active status (revoked devices require re-pairing)",
)
async def admin_unblock_device(
    device_id: uuid.UUID,
    request: Request,
    body: AdminActionReasonRequest | None = None,
    admin_user: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> DeskDeviceResponse:
    device = await admin_service.unblock_device(
        uow,
        device_id=device_id,
        admin_user_id=admin_user.id,
        reason=body.reason if body else None,
        request_id=_req_id(request),
    )
    return DeskDeviceResponse.model_validate(device)


@router.get(
    "/settings",
    response_model=list[AdminSystemSettingResponse],
    summary="List runtime-governable system business-rule parameters with bounds and overrides",
)
async def admin_list_settings(
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    settings_service: SystemSettingsService = Depends(get_system_settings_service),
) -> list[AdminSystemSettingResponse]:
    items = await settings_service.list_all(uow)
    return [
        AdminSystemSettingResponse(
            key=s.key,
            value=s.value,
            default_value=s.default_value,
            is_overridden=s.is_overridden,
            value_type=s.value_type,
            min_value=s.min_value,
            max_value=s.max_value,
            description=s.description,
            updated_by_user_id=s.updated_by_user_id,
            updated_at=s.updated_at,
        )
        for s in items
    ]


@router.patch(
    "/settings/{key}",
    response_model=AdminSystemSettingResponse,
    summary="Update a runtime system business-rule parameter in PostgreSQL with audit logging",
)
async def admin_update_setting(
    key: str,
    body: AdminUpdateSystemSettingRequest,
    request: Request,
    admin_user: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    settings_service: SystemSettingsService = Depends(get_system_settings_service),
) -> AdminSystemSettingResponse:
    updated = await settings_service.update_setting(
        uow,
        key=key,
        value=body.value,
        admin_user_id=admin_user.id,
        reason=body.reason,
        request_id=_req_id(request),
    )
    return AdminSystemSettingResponse(
        key=updated.key,
        value=updated.value,
        default_value=updated.default_value,
        is_overridden=updated.is_overridden,
        value_type=updated.value_type,
        min_value=updated.min_value,
        max_value=updated.max_value,
        description=updated.description,
        updated_by_user_id=updated.updated_by_user_id,
        updated_at=updated.updated_at,
    )


@router.get(
    "/activity",
    response_model=AdminActivitySummaryResponse,
    summary="Privacy-preserving operational activity monitoring across events, intents, and proposals",
)
async def admin_activity_summary(
    days: int = Query(default=7, ge=1, le=90),
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminActivitySummaryResponse:
    summary = await admin_service.get_activity_summary(uow, days=days)
    return AdminActivitySummaryResponse(
        window_days=summary["window_days"],
        since=summary["since"],
        total_events=summary["total_events"],
        active_users_count=summary["active_users_count"],
        active_devices_count=summary["active_devices_count"],
        events_by_category=summary["events_by_category"],
        top_event_types=[AdminTopEventTypeItem(**item) for item in summary["top_event_types"]],
        intents_by_source=summary["intents_by_source"],
        intents_by_status=summary["intents_by_status"],
        proposals_by_status=summary["proposals_by_status"],
        proposal_approval_rate_pct=summary["proposal_approval_rate_pct"],
        proposal_conflict_rate_pct=summary["proposal_conflict_rate_pct"],
        proposal_expiration_rate_pct=summary["proposal_expiration_rate_pct"],
    )


@router.get(
    "/audit-logs",
    response_model=PaginatedResponse[AdminAuditLogResponse],
    summary="Inspect immutable administrative audit logs with filtering",
)
async def admin_list_audit_logs(
    action: str | None = Query(default=None),
    target_type: str | None = Query(default=None),
    admin_user_id: uuid.UUID | None = Query(default=None),
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> PaginatedResponse[AdminAuditLogResponse]:
    items, total = await admin_service.list_audit_logs(
        uow,
        action=action,
        target_type=target_type,
        admin_user_id=admin_user_id,
        from_dt=from_date,
        to_dt=to_date,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[AdminAuditLogResponse](
        items=[AdminAuditLogResponse.model_validate(entry) for entry in items],
        total=total,
        limit=limit,
        offset=offset,
    )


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


@router.get(
    "/llm-logs",
    response_model=PaginatedResponse[AdminLlmLogItemResponse],
    summary="List privacy-preserving operational LLM telemetry records without transcripts",
)
async def admin_list_llm_logs(
    call_status: LlmCallStatus | None = Query(default=None, alias="status"),
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    admin_service: AdminService = Depends(get_admin_service),
) -> PaginatedResponse[AdminLlmLogItemResponse]:
    items, total = await admin_service.list_llm_logs(
        uow,
        status=call_status,
        days=days,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[AdminLlmLogItemResponse](
        items=[AdminLlmLogItemResponse.model_validate(entry) for entry in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/maintenance/run",
    response_model=AdminMaintenanceRunResponse,
    summary="Execute compliance housekeeping jobs (expire proposals, scrub transcripts, archive events, aggregates)",
)
async def admin_run_maintenance(
    body: AdminMaintenanceRunRequest,
    request: Request,
    admin_user: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    maintenance_service: MaintenanceService = Depends(get_maintenance_service),
) -> AdminMaintenanceRunResponse:
    res = await maintenance_service.run_maintenance(
        uow,
        admin_user_id=admin_user.id,
        jobs=body.jobs,
        target_date=body.target_date,
        request_id=_req_id(request),
    )
    return AdminMaintenanceRunResponse(
        executed_jobs=res.executed_jobs,
        expired_proposals_count=res.expired_proposals_count,
        scrubbed_intents_count=res.scrubbed_intents_count,
        scrubbed_proposals_count=res.scrubbed_proposals_count,
        archived_events_count=res.archived_events_count,
        recalculated_users_count=res.recalculated_users_count,
        recalculated_aggregates_count=res.recalculated_aggregates_count,
        executed_at=res.executed_at,
    )


@router.post(
    "/events/archive",
    response_model=AdminArchiveEventsResponse,
    summary="Mark raw domain events older than configured retention window as archived (MF-7)",
)
async def admin_archive_events(
    request: Request,
    admin_user: User = Depends(require_admin),
    uow: AsyncUnitOfWork = Depends(get_uow),
    analytics_service: AnalyticsService = Depends(get_analytics_service),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminArchiveEventsResponse:
    archived_count = await analytics_service.archive_expired_events(uow, commit=False)
    await admin_service.record_event_archive_audit(
        uow,
        admin_user_id=admin_user.id,
        archived_count=archived_count,
        request_id=_req_id(request),
    )
    return AdminArchiveEventsResponse(archived_events_count=archived_count)
