from __future__ import annotations

import uuid
from datetime import UTC, datetime, time
from typing import Any

from app.adapters.event_publisher import EventPublisher
from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError, QuotaExceededError
from app.db.models.enums import ChangeSource, EventCategory, NotificationPolicy, SubscriptionTier
from app.db.models.profile import ContextProfile
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.services.system_settings_service import SystemSettingsService


class ProfileService:
    """Context profiles CRUD and atomic single-active profile switching (MF-4, BR-F-02, BR-A-02)."""

    def __init__(
        self,
        *,
        settings: Settings,
        event_publisher: EventPublisher,
        system_settings: SystemSettingsService | None = None,
    ) -> None:
        self._settings = settings
        self._event_publisher = event_publisher
        self._system_settings = system_settings or SystemSettingsService(settings)

    async def list_profiles(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID
    ) -> list[ContextProfile]:
        return await uow.profiles.list_for_user(user_id)

    async def get_profile(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID, profile_id: uuid.UUID
    ) -> ContextProfile:
        profile = await uow.profiles.get_by_id_for_user(profile_id, user_id)
        if profile is None:
            raise NotFoundError("Context profile not found.")
        return profile

    async def create_profile(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        name: str,
        color_hex: str = "#3B82F6",
        physical_button_number: int | None = None,
        notification_policy: NotificationPolicy = NotificationPolicy.NORMAL,
        quiet_hours_start: time | None = None,
        quiet_hours_end: time | None = None,
        working_hours_start: time | None = None,
        working_hours_end: time | None = None,
        filter_rules: dict[str, Any] | None = None,
        ambient_behavior: dict[str, Any] | None = None,
    ) -> ContextProfile:
        if user.subscription_tier == SubscriptionTier.FREE:
            max_profiles = await self._system_settings.get_int(uow, "free_max_profiles")
            existing_count = await uow.profiles.count_for_user(user.id)
            if existing_count >= max_profiles:
                raise QuotaExceededError(
                    f"Free tier allows up to {max_profiles} context profiles. "
                    "Upgrade to Pro for unlimited profiles.",
                    error_code="PROFILE_LIMIT_REACHED",
                )

        if await uow.profiles.get_by_name_for_user(user.id, name) is not None:
            raise ConflictError(
                f"Context profile named '{name.strip()}' already exists.",
                error_code="PROFILE_NAME_EXISTS",
            )

        if physical_button_number is not None:
            btn_owner = await uow.profiles.get_by_button_for_user(user.id, physical_button_number)
            if btn_owner is not None:
                raise ConflictError(
                    f"Physical button {physical_button_number} is already assigned to '{btn_owner.name}'.",
                    error_code="BUTTON_ALREADY_ASSIGNED",
                )

        profile = await uow.profiles.create(
            ContextProfile(
                user_id=user.id,
                name=name.strip(),
                color_hex=color_hex,
                physical_button_number=physical_button_number,
                is_active=False,
                notification_policy=notification_policy,
                quiet_hours_start=quiet_hours_start,
                quiet_hours_end=quiet_hours_end,
                working_hours_start=working_hours_start,
                working_hours_end=working_hours_end,
                filter_rules=filter_rules or {},
                ambient_behavior=ambient_behavior or {},
            )
        )
        await uow.commit()
        return profile

    async def update_profile(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        profile_id: uuid.UUID,
        updates: dict[str, Any],
    ) -> ContextProfile:
        profile = await uow.profiles.get_by_id_for_user(profile_id, user_id)
        if profile is None:
            raise NotFoundError("Context profile not found.")

        if "name" in updates and updates["name"] is not None:
            new_name = str(updates["name"]).strip()
            existing = await uow.profiles.get_by_name_for_user(user_id, new_name)
            if existing is not None and existing.id != profile.id:
                raise ConflictError(
                    f"Context profile named '{new_name}' already exists.",
                    error_code="PROFILE_NAME_EXISTS",
                )
            profile.name = new_name

        if "physical_button_number" in updates:
            btn = updates["physical_button_number"]
            if btn is not None:
                existing_btn = await uow.profiles.get_by_button_for_user(user_id, btn)
                if existing_btn is not None and existing_btn.id != profile.id:
                    raise ConflictError(
                        f"Physical button {btn} is already assigned to '{existing_btn.name}'.",
                        error_code="BUTTON_ALREADY_ASSIGNED",
                    )
            profile.physical_button_number = btn

        for field in (
            "color_hex",
            "notification_policy",
            "quiet_hours_start",
            "quiet_hours_end",
            "working_hours_start",
            "working_hours_end",
            "filter_rules",
            "ambient_behavior",
        ):
            if field in updates:
                setattr(profile, field, updates[field])

        await uow.commit()
        await uow.session.refresh(profile)
        return profile

    async def activate_profile(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        profile_id: uuid.UUID,
        source: ChangeSource = ChangeSource.WEB,
        device_id: uuid.UUID | None = None,
        commit: bool = True,
    ) -> ContextProfile:
        now = datetime.now(UTC)
        previous, activated = await uow.profiles.activate_profile(
            user_id=user_id,
            target_profile_id=profile_id,
            source=source,
            switched_at=now,
        )
        if activated is None:
            raise NotFoundError("Context profile not found.")

        await self._event_publisher.publish(
            uow,
            event_id=uuid.uuid4(),
            user_id=user_id,
            device_id=device_id,
            category=EventCategory.CONTEXT,
            event_type="context.profile_switched",
            source=source,
            occurred_at=now,
            payload={
                "previous_profile_id": str(previous.id) if previous else None,
                "active_profile_id": str(activated.id),
                "active_profile_name": activated.name,
                "button_number": activated.physical_button_number,
            },
        )
        if commit:
            await uow.commit()
        return activated

    async def delete_profile(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID, profile_id: uuid.UUID
    ) -> None:
        profile = await uow.profiles.get_by_id_for_user(profile_id, user_id)
        if profile is None:
            raise NotFoundError("Context profile not found.")
        if profile.is_active:
            raise ConflictError(
                "Cannot delete the currently active context profile (BR-F-02). Activate another profile first.",
                error_code="CANNOT_DELETE_ACTIVE_PROFILE",
            )
        task_count = await uow.tasks.count_all_for_profile(profile_id, user_id)
        if task_count > 0:
            raise ConflictError(
                f"Cannot delete profile '{profile.name}' while {task_count} task(s) are assigned to it (BR-F-01).",
                error_code="PROFILE_HAS_TASKS",
            )
        await uow.profiles.delete(profile_id, user_id)
        await uow.commit()
