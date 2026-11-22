from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.db.models.device import DeskDevice
from app.db.models.enums import DeviceStatus, SubscriptionTier
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork


class AdminService:
    """Privacy-preserving system administration (Section 3.1 & 4.1: NO access to private task content)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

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
    ) -> User:
        user = await uow.users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found.")
        if subscription_tier is not None:
            user.subscription_tier = subscription_tier
        if is_active is not None:
            user.is_active = is_active
        await uow.commit()
        await uow.session.refresh(user)
        return user

    async def list_devices(
        self,
        uow: AsyncUnitOfWork,
        *,
        status: DeviceStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[DeskDevice], int]:
        return await uow.devices.list_all_paginated(limit=limit, offset=offset, status=status)

    async def block_device(self, uow: AsyncUnitOfWork, *, device_id: uuid.UUID) -> DeskDevice:
        device = await uow.devices.get_by_id(device_id)
        if device is None:
            raise NotFoundError("Desk device not found.")
        device.status = DeviceStatus.BLOCKED
        await uow.commit()
        await uow.session.refresh(device)
        return device

    async def get_llm_usage_summary(
        self, uow: AsyncUnitOfWork, *, days: int = 30
    ) -> dict[str, Any]:
        since = datetime.now(UTC) - timedelta(days=days)
        summary = await uow.llm_usage.get_admin_summary_since(since)
        summary["window_days"] = days
        summary["bo5_budget_per_user_usd"] = self._settings.monthly_cost_budget_per_user_usd
        summary["within_bo5_budget"] = (
            float(summary["cost_per_active_user_usd"]) <= self._settings.monthly_cost_budget_per_user_usd
        )
        return summary
