from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.db.models.admin import AdminAuditLog
from app.db.models.device import DeskDevice
from app.db.models.enums import DeviceStatus, LlmCallStatus, SubscriptionTier, UserRole
from app.db.models.llm_usage import LlmUsageLog
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.services.system_settings_service import SystemSettingsService


class AdminService:
    """Privacy-preserving system administration (Section 3.1 & 4.1: NO access to private task content)."""

    def __init__(
        self, settings: Settings, *, system_settings: SystemSettingsService | None = None
    ) -> None:
        self._settings = settings
        self._system_settings = system_settings or SystemSettingsService(settings)

    async def get_system_health(self, uow: AsyncUnitOfWork) -> dict[str, Any]:
        db_ok = await uow.ping()
        users_total = await uow.users.count_all()
        devices_by_status = await uow.devices.count_all_by_status()
        events_total = await uow.events.count_all()
        pending_proposals = await uow.proposals.count_pending_all()
        return {
            "status": "healthy" if db_ok else "degraded",
            "database_connected": db_ok,
            "users_total": users_total,
            "devices_by_status": devices_by_status,
            "events_total": events_total,
            "pending_proposals_total": pending_proposals,
            "llm_model": self._settings.gemini_model,
            "llm_configured": bool(self._settings.gemini_api_key.strip()),
            "checked_at": datetime.now(UTC),
        }

    async def list_users_metadata(
        self, uow: AsyncUnitOfWork, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        """Return strictly non-private user metadata and quota stats (never task contents)."""
        users, total = await uow.users.list_paginated(limit=limit, offset=offset)
        month_start = datetime.now(UTC).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        items: list[dict[str, Any]] = []
        for u in users:
            device_count = await uow.devices.count_for_user(u.id)
            llm_calls = await uow.llm_usage.count_user_calls_since(u.id, month_start)
            items.append(
                {
                    "id": u.id,
                    "email": u.email,
                    "full_name": u.full_name,
                    "role": u.role,
                    "subscription_tier": u.subscription_tier,
                    "is_active": u.is_active,
                    "locale": u.locale,
                    "timezone": u.timezone,
                    "device_count": device_count,
                    "llm_calls_this_month": llm_calls,
                    "created_at": u.created_at,
                }
            )
        return items, total

    async def update_user_tier(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        subscription_tier: SubscriptionTier | None = None,
        is_active: bool | None = None,
        admin_user_id: uuid.UUID | None = None,
        reason: str | None = None,
        request_id: str | None = None,
    ) -> User:
        user = await uow.users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found.")
        old_val = {
            "subscription_tier": user.subscription_tier.value,
            "is_active": user.is_active,
        }
        if subscription_tier is not None:
            user.subscription_tier = subscription_tier
        if is_active is not None:
            user.is_active = is_active
        new_val = {
            "subscription_tier": user.subscription_tier.value,
            "is_active": user.is_active,
        }
        await uow.admin.create_audit_log(
            AdminAuditLog(
                admin_user_id=admin_user_id,
                action="user.tier_updated",
                target_type="user",
                target_id=str(user.id),
                old_value=old_val,
                new_value=new_val,
                reason=reason,
                request_id=request_id,
            )
        )
        await uow.commit()
        await uow.session.refresh(user)
        return user

    async def update_user_role(
        self,
        uow: AsyncUnitOfWork,
        *,
        target_user_id: uuid.UUID,
        new_role: UserRole,
        admin_user_id: uuid.UUID,
        reason: str | None = None,
        request_id: str | None = None,
    ) -> User:
        """Promote or demote a user role while protecting self-admin and last active admin."""
        if target_user_id == admin_user_id and new_role != UserRole.ADMIN:
            raise ConflictError(
                "Administrators cannot demote themselves.",
                error_code="SELF_ROLE_CHANGE_FORBIDDEN",
            )
        user = await uow.users.get_by_id(target_user_id)
        if user is None:
            raise NotFoundError("User not found.")

        if user.role == UserRole.ADMIN and new_role != UserRole.ADMIN:
            active_admins = await uow.users.count_active_admins()
            if active_admins <= 1:
                raise ConflictError(
                    "Cannot demote the last active administrator.",
                    error_code="LAST_ADMIN_PROTECTED",
                )

        old_role = user.role.value
        user.role = new_role
        await uow.admin.create_audit_log(
            AdminAuditLog(
                admin_user_id=admin_user_id,
                action="user.role_updated",
                target_type="user",
                target_id=str(user.id),
                old_value={"role": old_role},
                new_value={"role": new_role.value},
                reason=reason,
                request_id=request_id,
            )
        )
        await uow.commit()
        await uow.session.refresh(user)
        return user

    async def force_logout_user(
        self,
        uow: AsyncUnitOfWork,
        *,
        target_user_id: uuid.UUID,
        admin_user_id: uuid.UUID,
        reason: str | None = None,
        request_id: str | None = None,
    ) -> int:
        user = await uow.users.get_by_id(target_user_id)
        if user is None:
            raise NotFoundError("User not found.")
        revoked = await uow.users.revoke_all_user_tokens(target_user_id, datetime.now(UTC))
        await uow.admin.create_audit_log(
            AdminAuditLog(
                admin_user_id=admin_user_id,
                action="user.force_logout",
                target_type="user",
                target_id=str(user.id),
                new_value={"revoked_sessions": revoked},
                reason=reason,
                request_id=request_id,
            )
        )
        await uow.commit()
        return revoked

    async def list_devices(
        self,
        uow: AsyncUnitOfWork,
        *,
        status: DeviceStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[DeskDevice], int]:
        return await uow.devices.list_all_paginated(limit=limit, offset=offset, status=status)

    async def block_device(
        self,
        uow: AsyncUnitOfWork,
        *,
        device_id: uuid.UUID,
        admin_user_id: uuid.UUID | None = None,
        reason: str | None = None,
        request_id: str | None = None,
    ) -> DeskDevice:
        device = await uow.devices.get_by_id(device_id)
        if device is None:
            raise NotFoundError("Desk device not found.")
        prev_status = device.status.value
        device.status = DeviceStatus.BLOCKED
        await uow.admin.create_audit_log(
            AdminAuditLog(
                admin_user_id=admin_user_id,
                action="device.blocked",
                target_type="device",
                target_id=str(device.id),
                old_value={"status": prev_status},
                new_value={"status": DeviceStatus.BLOCKED.value},
                reason=reason,
                request_id=request_id,
            )
        )
        await uow.commit()
        await uow.session.refresh(device)
        return device

    async def unblock_device(
        self,
        uow: AsyncUnitOfWork,
        *,
        device_id: uuid.UUID,
        admin_user_id: uuid.UUID,
        reason: str | None = None,
        request_id: str | None = None,
    ) -> DeskDevice:
        device = await uow.devices.get_by_id(device_id)
        if device is None:
            raise NotFoundError("Desk device not found.")
        if device.status == DeviceStatus.REVOKED:
            raise ConflictError(
                "Revoked devices must be re-paired and cannot be unblocked.",
                error_code="DEVICE_REVOKED_REPAIR_REQUIRED",
            )
        prev_status = device.status.value
        device.status = DeviceStatus.ACTIVE
        await uow.admin.create_audit_log(
            AdminAuditLog(
                admin_user_id=admin_user_id,
                action="device.unblocked",
                target_type="device",
                target_id=str(device.id),
                old_value={"status": prev_status},
                new_value={"status": DeviceStatus.ACTIVE.value},
                reason=reason,
                request_id=request_id,
            )
        )
        await uow.commit()
        await uow.session.refresh(device)
        return device

    async def get_llm_usage_summary(
        self, uow: AsyncUnitOfWork, *, days: int = 30
    ) -> dict[str, Any]:
        since = datetime.now(UTC) - timedelta(days=days)
        summary = await uow.llm_usage.get_admin_summary_since(since)
        budget = await self._system_settings.get_float(uow, "monthly_cost_budget_per_user_usd")
        summary["window_days"] = days
        summary["bo5_budget_per_user_usd"] = budget
        summary["within_bo5_budget"] = float(summary["cost_per_active_user_usd"]) <= budget
        return summary

    async def get_activity_summary(
        self, uow: AsyncUnitOfWork, *, days: int = 7
    ) -> dict[str, Any]:
        """Return aggregated, non-private operational activity telemetry."""
        since = datetime.now(UTC) - timedelta(days=days)
        events_summary = await uow.events.get_activity_summary_since(since)
        intents_summary = await uow.intents.get_activity_counts_since(since)
        proposals_by_status = await uow.proposals.get_activity_counts_since(since)

        proposals_total = sum(proposals_by_status.values())
        applied = proposals_by_status.get("applied", 0) + proposals_by_status.get("approved", 0)
        conflicted = proposals_by_status.get("conflicted", 0)
        expired = proposals_by_status.get("expired", 0)

        return {
            "window_days": days,
            "since": since,
            "total_events": events_summary["total_events"],
            "active_users_count": events_summary["active_users_count"],
            "active_devices_count": events_summary["active_devices_count"],
            "events_by_category": events_summary["by_category"],
            "top_event_types": events_summary["top_event_types"],
            "intents_by_source": intents_summary["by_source"],
            "intents_by_status": intents_summary["by_status"],
            "proposals_by_status": proposals_by_status,
            "proposal_approval_rate_pct": (
                round(applied * 100.0 / proposals_total, 2) if proposals_total > 0 else None
            ),
            "proposal_conflict_rate_pct": (
                round(conflicted * 100.0 / proposals_total, 2) if proposals_total > 0 else None
            ),
            "proposal_expiration_rate_pct": (
                round(expired * 100.0 / proposals_total, 2) if proposals_total > 0 else None
            ),
        }

    async def list_audit_logs(
        self,
        uow: AsyncUnitOfWork,
        *,
        action: str | None = None,
        target_type: str | None = None,
        admin_user_id: uuid.UUID | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AdminAuditLog], int]:
        return await uow.admin.list_audit_logs(
            action=action,
            target_type=target_type,
            admin_user_id=admin_user_id,
            from_dt=from_dt,
            to_dt=to_dt,
            limit=limit,
            offset=offset,
        )

    async def list_llm_logs(
        self,
        uow: AsyncUnitOfWork,
        *,
        status: LlmCallStatus | None = None,
        days: int = 30,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[LlmUsageLog], int]:
        since = datetime.now(UTC) - timedelta(days=days)
        return await uow.llm_usage.list_logs_filtered(
            status=status,
            since=since,
            limit=limit,
            offset=offset,
        )

    async def record_event_archive_audit(
        self,
        uow: AsyncUnitOfWork,
        *,
        admin_user_id: uuid.UUID,
        archived_count: int,
        request_id: str | None = None,
    ) -> None:
        await uow.admin.create_audit_log(
            AdminAuditLog(
                admin_user_id=admin_user_id,
                action="maintenance.events_archived",
                target_type="domain_events",
                target_id="archive",
                new_value={"archived_events_count": archived_count},
                request_id=request_id,
            )
        )
        await uow.commit()
