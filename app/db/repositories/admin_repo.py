from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models.admin import AdminAuditLog, SystemSetting
from app.db.repositories.base import BaseRepository


class AdminRepository(BaseRepository):
    """Persistence for dynamic system settings and immutable admin audit logs."""

    async def get_setting(self, key: str) -> SystemSetting | None:
        return await self.session.get(SystemSetting, key)

    async def list_settings(self) -> list[SystemSetting]:
        stmt = select(SystemSetting).order_by(SystemSetting.key.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def upsert_setting(
        self,
        *,
        key: str,
        value_json: dict[str, Any],
        value_type: str,
        description: str,
        updated_by_user_id: uuid.UUID | None,
        updated_at: datetime,
    ) -> SystemSetting:
        stmt = (
            pg_insert(SystemSetting)
            .values(
                key=key,
                value_json=value_json,
                value_type=value_type,
                description=description,
                updated_by_user_id=updated_by_user_id,
                updated_at=updated_at,
            )
            .on_conflict_do_update(
                index_elements=["key"],
                set_={
                    "value_json": value_json,
                    "value_type": value_type,
                    "description": description,
                    "updated_by_user_id": updated_by_user_id,
                    "updated_at": updated_at,
                },
            )
        )
        await self.session.execute(stmt)
        await self.session.flush()
        setting = await self.session.get(SystemSetting, key)
        assert setting is not None
        return setting

    async def create_audit_log(self, entry: AdminAuditLog) -> AdminAuditLog:
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def list_audit_logs(
        self,
        *,
        action: str | None = None,
        target_type: str | None = None,
        admin_user_id: uuid.UUID | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AdminAuditLog], int]:
        filters = []
        if action is not None:
            filters.append(AdminAuditLog.action == action)
        if target_type is not None:
            filters.append(AdminAuditLog.target_type == target_type)
        if admin_user_id is not None:
            filters.append(AdminAuditLog.admin_user_id == admin_user_id)
        if from_dt is not None:
            filters.append(AdminAuditLog.created_at >= from_dt)
        if to_dt is not None:
            filters.append(AdminAuditLog.created_at <= to_dt)

        total = int(
            (
                await self.session.execute(
                    select(func.count()).select_from(AdminAuditLog).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(AdminAuditLog)
            .where(*filters)
            .order_by(AdminAuditLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total
