from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models.enums import ChangeSource, EventCategory
from app.db.models.event import DomainEvent
from app.db.repositories.base import BaseRepository


class EventRepository(BaseRepository):
    """Append-only event repository with PostgreSQL ON CONFLICT UUID deduplication (MF-6, BR-F-04)."""

    async def insert_idempotent(
        self,
        *,
        event_id: uuid.UUID,
        user_id: uuid.UUID,
        category: EventCategory,
        event_type: str,
        source: ChangeSource,
        occurred_at: datetime,
        payload: dict[str, Any],
        device_id: uuid.UUID | None = None,
        sequence_number: int | None = None,
    ) -> tuple[DomainEvent, bool]:
        """Insert event once per UUID. Returns (event, created_flag)."""
        stmt = (
            pg_insert(DomainEvent)
            .values(
                id=event_id,
                user_id=user_id,
                device_id=device_id,
                category=category,
                event_type=event_type,
                source=source,
                sequence_number=sequence_number,
                payload=payload,
                occurred_at=occurred_at,
            )
            .on_conflict_do_nothing(index_elements=["id"])
            .returning(DomainEvent.id)
        )
        inserted_id = (await self.session.execute(stmt)).scalar_one_or_none()
        created = inserted_id is not None
        event = await self.session.get(DomainEvent, event_id)
        assert event is not None
        return event, created

    async def list_filtered(
        self,
        *,
        user_id: uuid.UUID,
        category: EventCategory | None = None,
        event_type: str | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[DomainEvent], int]:
        filters = [DomainEvent.user_id == user_id]
        if category is not None:
            filters.append(DomainEvent.category == category)
        if event_type is not None:
            filters.append(DomainEvent.event_type == event_type)
        if from_dt is not None:
            filters.append(DomainEvent.occurred_at >= from_dt)
        if to_dt is not None:
            filters.append(DomainEvent.occurred_at <= to_dt)

        total = int(
            (
                await self.session.execute(
                    select(func.count()).select_from(DomainEvent).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(DomainEvent)
            .where(*filters)
            .order_by(DomainEvent.occurred_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def list_all_for_export(self, user_id: uuid.UUID) -> list[DomainEvent]:
        stmt = (
            select(DomainEvent)
            .where(DomainEvent.user_id == user_id)
            .order_by(DomainEvent.occurred_at.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def count_all(self) -> int:
        return int(
            (await self.session.execute(select(func.count()).select_from(DomainEvent))).scalar_one()
        )

    async def mark_archived_before(self, cutoff: datetime, archived_at: datetime) -> int:
        result = await self.session.execute(
            update(DomainEvent)
            .where(DomainEvent.archived_at.is_(None), DomainEvent.occurred_at < cutoff)
            .values(archived_at=archived_at)
        )
        await self.session.flush()
        return int(result.rowcount or 0)
