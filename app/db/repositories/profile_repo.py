from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, func, or_, select, update

from app.db.models.enums import ChangeSource
from app.db.models.profile import ContextProfile, ProfileActivityInterval
from app.db.repositories.base import BaseRepository


class ProfileRepository(BaseRepository):
    """Persistence operations for context profiles and activity intervals (MF-4, BR-F-02, BR-COMP-02)."""

    async def count_for_user(self, user_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(ContextProfile)
            .where(ContextProfile.user_id == user_id)
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def list_for_user(self, user_id: uuid.UUID) -> list[ContextProfile]:
        stmt = (
            select(ContextProfile)
            .where(ContextProfile.user_id == user_id)
            .order_by(
                ContextProfile.physical_button_number.asc().nulls_last(),
                ContextProfile.created_at.asc(),
            )
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_by_id_for_user(
        self, profile_id: uuid.UUID, user_id: uuid.UUID
    ) -> ContextProfile | None:
        stmt = select(ContextProfile).where(
            ContextProfile.id == profile_id, ContextProfile.user_id == user_id
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_user(self, user_id: uuid.UUID) -> ContextProfile | None:
        stmt = select(ContextProfile).where(
            ContextProfile.user_id == user_id, ContextProfile.is_active.is_(True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_button_for_user(
        self, user_id: uuid.UUID, button_number: int
    ) -> ContextProfile | None:
        stmt = select(ContextProfile).where(
            ContextProfile.user_id == user_id,
            ContextProfile.physical_button_number == button_number,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_name_for_user(
        self, user_id: uuid.UUID, name: str
    ) -> ContextProfile | None:
        stmt = select(ContextProfile).where(
            ContextProfile.user_id == user_id,
            func.lower(ContextProfile.name) == name.strip().lower(),
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def create(self, profile: ContextProfile) -> ContextProfile:
        self.session.add(profile)
        await self.session.flush()
        return profile

    async def activate_profile(
        self,
        *,
        user_id: uuid.UUID,
        target_profile_id: uuid.UUID,
        source: ChangeSource,
        switched_at: datetime,
    ) -> tuple[ContextProfile | None, ContextProfile | None]:
        """Atomically deactivate current profile and activate target profile under row lock (BR-F-02)."""
        # Lock all profiles of this user in deterministic order to prevent concurrent races.
        lock_stmt = (
            select(ContextProfile)
            .where(ContextProfile.user_id == user_id)
            .order_by(ContextProfile.id.asc())
            .with_for_update()
        )
        profiles = list((await self.session.execute(lock_stmt)).scalars().all())
        previous_active = next((p for p in profiles if p.is_active), None)
        target = next((p for p in profiles if p.id == target_profile_id), None)
        if target is None:
            return previous_active, None

        if previous_active is not None and previous_active.id == target.id:
            return previous_active, target

        # Step 1: deactivate previous profile first so partial unique index never collides.
        await self.session.execute(
            update(ContextProfile)
            .where(ContextProfile.user_id == user_id, ContextProfile.is_active.is_(True))
            .values(is_active=False, updated_at=switched_at)
        )
        # Step 2: activate target profile.
        await self.session.execute(
            update(ContextProfile)
            .where(ContextProfile.id == target_profile_id)
            .values(is_active=True, updated_at=switched_at)
        )
        # Step 3: close previous open interval and open a new one (BR-COMP-02).
        await self.session.execute(
            update(ProfileActivityInterval)
            .where(
                ProfileActivityInterval.user_id == user_id,
                ProfileActivityInterval.deactivated_at.is_(None),
            )
            .values(deactivated_at=switched_at)
        )
        self.session.add(
            ProfileActivityInterval(
                user_id=user_id,
                profile_id=target_profile_id,
                activated_at=switched_at,
                source=source,
            )
        )
        await self.session.flush()
        await self.session.refresh(target)
        return previous_active, target

    async def open_initial_interval(
        self, *, user_id: uuid.UUID, profile_id: uuid.UUID, activated_at: datetime, source: ChangeSource
    ) -> ProfileActivityInterval:
        interval = ProfileActivityInterval(
            user_id=user_id,
            profile_id=profile_id,
            activated_at=activated_at,
            source=source,
        )
        self.session.add(interval)
        await self.session.flush()
        return interval

    async def list_intervals_overlapping(
        self,
        *,
        user_id: uuid.UUID,
        window_start: datetime,
        window_end: datetime,
    ) -> list[ProfileActivityInterval]:
        stmt = (
            select(ProfileActivityInterval)
            .where(
                ProfileActivityInterval.user_id == user_id,
                ProfileActivityInterval.activated_at < window_end,
                or_(
                    ProfileActivityInterval.deactivated_at.is_(None),
                    ProfileActivityInterval.deactivated_at > window_start,
                ),
            )
            .order_by(ProfileActivityInterval.activated_at.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def delete(self, profile_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        result = await self.session.execute(
            delete(ContextProfile).where(
                ContextProfile.id == profile_id, ContextProfile.user_id == user_id
            )
        )
        await self.session.flush()
        return (result.rowcount or 0) > 0
