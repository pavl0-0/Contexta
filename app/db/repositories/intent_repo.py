from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, update

from app.db.models.enums import ChangeSource, IntentType
from app.db.models.intent import Intent
from app.db.repositories.base import BaseRepository


class IntentRepository(BaseRepository):
    """Persistence operations for unified user/voice/device/sync intents (MF-3)."""

    async def create(self, intent: Intent) -> Intent:
        self.session.add(intent)
        await self.session.flush()
        return intent

    async def get_by_id_for_user(
        self, intent_id: uuid.UUID, user_id: uuid.UUID
    ) -> Intent | None:
        stmt = select(Intent).where(Intent.id == intent_id, Intent.user_id == user_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_for_user(
        self,
        *,
        user_id: uuid.UUID,
        intent_type: IntentType | None = None,
        source: ChangeSource | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Intent], int]:
        filters = [Intent.user_id == user_id]
        if intent_type is not None:
            filters.append(Intent.intent_type == intent_type)
        if source is not None:
            filters.append(Intent.source == source)

        total = int(
            (await self.session.execute(select(func.count()).select_from(Intent).where(*filters)))
            .scalar_one()
        )
        stmt = (
            select(Intent)
            .where(*filters)
            .order_by(Intent.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def list_all_for_export(self, user_id: uuid.UUID) -> list[Intent]:
        stmt = select(Intent).where(Intent.user_id == user_id).order_by(Intent.created_at.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def scrub_transcripts_before(self, user_id: uuid.UUID, cutoff: datetime) -> int:
        result = await self.session.execute(
            update(Intent)
            .where(
                Intent.user_id == user_id,
                Intent.raw_input.is_not(None),
                Intent.created_at < cutoff,
            )
            .values(raw_input=None)
        )
        return int(result.rowcount or 0)

    async def get_activity_counts_since(self, since: datetime) -> dict[str, dict[str, int]]:
        src_rows = (
            await self.session.execute(
                select(Intent.source, func.count())
                .where(Intent.created_at >= since)
                .group_by(Intent.source)
            )
        ).all()
        st_rows = (
            await self.session.execute(
                select(Intent.execution_status, func.count())
                .where(Intent.created_at >= since)
                .group_by(Intent.execution_status)
            )
        ).all()
        return {
            "by_source": {str(src.value): int(cnt) for src, cnt in src_rows},
            "by_status": {str(st.value): int(cnt) for st, cnt in st_rows},
        }
