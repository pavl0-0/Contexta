from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, func, select, update

from app.db.models.enums import UserRole
from app.db.models.task import Task
from app.db.models.user import RefreshToken, User
from app.db.repositories.base import BaseRepository


class UserRepository(BaseRepository):
    """Persistence operations for users and refresh tokens."""

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(User.email == email.strip().lower())
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_google_sub(self, google_sub: str) -> User | None:
        stmt = select(User).where(User.google_sub == google_sub)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, user: User) -> User:
        self.session.add(user)
        await self.session.flush()
        return user

    async def list_paginated(self, *, limit: int, offset: int) -> tuple[list[User], int]:
        total = int(
            (await self.session.execute(select(func.count()).select_from(User))).scalar_one()
        )
        stmt = select(User).order_by(User.created_at.desc()).limit(limit).offset(offset)
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def count_all(self) -> int:
        return int(
            (await self.session.execute(select(func.count()).select_from(User))).scalar_one()
        )

    async def count_active_admins(self) -> int:
        stmt = (
            select(func.count())
            .select_from(User)
            .where(User.role == UserRole.ADMIN, User.is_active.is_(True))
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def list_all_active_ids(self) -> list[uuid.UUID]:
        stmt = select(User.id).where(User.is_active.is_(True))
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_users_with_retention(self) -> list[tuple[uuid.UUID, int]]:
        stmt = select(User.id, User.transcript_retention_days)
        rows = (await self.session.execute(stmt)).all()
        return [(uid, int(days)) for uid, days in rows]

    async def delete_user_gdpr(self, user_id: uuid.UUID) -> bool:
        """Delete user tasks first (respecting tasks.profile_id RESTRICT), then cascade-delete user."""
        await self.session.execute(delete(Task).where(Task.user_id == user_id))
        result = await self.session.execute(delete(User).where(User.id == user_id))
        await self.session.flush()
        return (result.rowcount or 0) > 0

    # --- Refresh tokens ---
    async def create_refresh_token(self, token: RefreshToken) -> RefreshToken:
        self.session.add(token)
        await self.session.flush()
        return token

    async def get_refresh_token_by_hash(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def revoke_refresh_token(self, token_id: uuid.UUID, revoked_at: datetime) -> None:
        await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.id == token_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=revoked_at)
        )

    async def revoke_token_family(self, family_id: uuid.UUID, revoked_at: datetime) -> None:
        await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=revoked_at)
        )

    async def revoke_all_user_tokens(self, user_id: uuid.UUID, revoked_at: datetime) -> int:
        result = await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=revoked_at)
        )
        return int(result.rowcount or 0)
