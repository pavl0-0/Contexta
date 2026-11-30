from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import Settings
from app.core.exceptions import DomainValidationError, NotFoundError
from app.db.models.enums import SubscriptionTier
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.services.system_settings_service import SystemSettingsService


class UserService:
    """User settings, quota inspection, and GDPR export/deletion (CR-6)."""

    def __init__(
        self, settings: Settings, *, system_settings: SystemSettingsService | None = None
    ) -> None:
        self._settings = settings
        self._system_settings = system_settings or SystemSettingsService(settings)

    async def get_profile_summary(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID
    ) -> dict[str, Any]:
        user = await uow.users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found.")
        active_profile = await uow.profiles.get_active_for_user(user_id)
        month_start = datetime.now(UTC).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        llm_used = await uow.llm_usage.count_user_calls_since(user_id, month_start)
        free_quota = await self._system_settings.get_int(uow, "free_monthly_llm_quota")
        llm_limit = None if user.subscription_tier == SubscriptionTier.PRO else free_quota
        return {
            "user": user,
            "active_profile_id": active_profile.id if active_profile else None,
            "llm_used_this_month": llm_used,
            "llm_monthly_limit": llm_limit,
        }

    async def update_me(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        full_name: str | None = None,
        locale: str | None = None,
        user_timezone: str | None = None,
        transcript_retention_days: int | None = None,
    ) -> User:
        user = await uow.users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found.")

        if full_name is not None:
            user.full_name = full_name.strip()
        if locale is not None:
            if locale not in ("uk", "en"):
                raise DomainValidationError("Locale must be 'uk' or 'en'.")
            user.locale = locale
        if user_timezone is not None:
            try:
                ZoneInfo(user_timezone)
            except ZoneInfoNotFoundError as exc:
                raise DomainValidationError(f"Unknown IANA timezone '{user_timezone}'.") from exc
            user.timezone = user_timezone
        if transcript_retention_days is not None:
            if transcript_retention_days not in (0, 7, 30):
                raise DomainValidationError("transcript_retention_days must be 0, 7, or 30.")
            user.transcript_retention_days = transcript_retention_days
            now = datetime.now(UTC)
            cutoff = now if transcript_retention_days == 0 else now - timedelta(days=transcript_retention_days)
            await uow.intents.scrub_transcripts_before(user_id, cutoff)

        await uow.commit()
        await uow.session.refresh(user)
        return user

    async def export_user_data(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID
    ) -> dict[str, Any]:
        """Export all personal data in structured JSON format (CR-6 / GDPR)."""
        user = await uow.users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found.")

        profiles = await uow.profiles.list_for_user(user_id)
        devices = await uow.devices.list_for_user(user_id)
        tasks = await uow.tasks.list_all_for_export(user_id)
        intents = await uow.intents.list_all_for_export(user_id)
        proposals = await uow.proposals.list_all_for_export(user_id)
        events = await uow.events.list_all_for_export(user_id)
        aggregates = await uow.aggregates.list_for_user(user_id=user_id)

        return {
            "exported_at": datetime.now(UTC).isoformat(),
            "user": {
                "id": str(user.id),
                "email": user.email,
                "full_name": user.full_name,
                "role": user.role.value,
                "subscription_tier": user.subscription_tier.value,
                "locale": user.locale,
                "timezone": user.timezone,
                "transcript_retention_days": user.transcript_retention_days,
                "created_at": user.created_at.isoformat(),
            },
            "context_profiles": [
                {
                    "id": str(p.id),
                    "name": p.name,
                    "color_hex": p.color_hex,
                    "physical_button_number": p.physical_button_number,
                    "is_active": p.is_active,
                    "notification_policy": p.notification_policy.value,
                }
                for p in profiles
            ],
            "desk_devices": [
                {
                    "id": str(d.id),
                    "name": d.name,
                    "hardware_uid": d.hardware_uid,
                    "status": d.status.value,
                    "light_threshold_lux": d.light_threshold_lux,
                    "inactivity_timeout_minutes": d.inactivity_timeout_minutes,
                }
                for d in devices
            ],
            "tasks": [
                {
                    "id": str(t.id),
                    "profile_id": str(t.profile_id),
                    "title": t.title,
                    "description": t.description,
                    "status": t.status.value,
                    "priority": t.priority.value,
                    "due_at": t.due_at.isoformat() if t.due_at else None,
                    "version": t.version,
                    "deleted_at": t.deleted_at.isoformat() if t.deleted_at else None,
                    "subtasks": [
                        {"id": str(s.id), "title": s.title, "is_completed": s.is_completed}
                        for s in t.subtasks
                    ],
                }
                for t in tasks
            ],
            "intents": [
                {
                    "id": str(i.id),
                    "intent_type": i.intent_type.value,
                    "source": i.source.value,
                    "raw_input": i.raw_input,
                    "execution_status": i.execution_status.value,
                    "created_at": i.created_at.isoformat(),
                }
                for i in intents
            ],
            "change_proposals": [
                {
                    "id": str(cp.id),
                    "source": cp.source.value,
                    "intent_type": cp.intent_type.value,
                    "status": cp.status.value,
                    "original_request_text": cp.original_request_text,
                    "previous_payload": cp.previous_payload,
                    "proposed_payload": cp.proposed_payload,
                    "applied_payload": cp.applied_payload,
                    "decided_at": cp.decided_at.isoformat() if cp.decided_at else None,
                    "created_at": cp.created_at.isoformat(),
                }
                for cp in proposals
            ],
            "domain_events": [
                {
                    "id": str(e.id),
                    "category": e.category.value,
                    "event_type": e.event_type,
                    "source": e.source.value,
                    "occurred_at": e.occurred_at.isoformat(),
                    "payload": e.payload,
                }
                for e in events
            ],
            "execution_aggregates": [
                {
                    "id": str(a.id),
                    "profile_id": str(a.profile_id) if a.profile_id else None,
                    "period_type": a.period_type.value,
                    "period_start": a.period_start.isoformat(),
                    "period_end": a.period_end.isoformat(),
                    "on_time_rate_pct": float(a.on_time_rate_pct) if a.on_time_rate_pct is not None else None,
                    "profile_duration_seconds": a.profile_duration_seconds,
                }
                for a in aggregates
            ],
        }

    async def delete_account(self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID) -> None:
        """Full GDPR account and personal data erasure (CR-6)."""
        deleted = await uow.users.delete_user_gdpr(user_id)
        if not deleted:
            raise NotFoundError("User not found.")
        await uow.commit()
