from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Protocol

from app.db.models.enums import ChangeSource, EventCategory
from app.db.models.event import DomainEvent
from app.db.uow import AsyncUnitOfWork


class EventPublisher(Protocol):
    """Abstraction over event ingestion / broker publishing (MF-6, BR-F-04)."""

    async def publish(
        self,
        uow: AsyncUnitOfWork,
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
    ) -> tuple[DomainEvent, bool]: ...


class PostgresEventPublisher:
    """Default transactional event publisher writing idempotently to domain_events."""

    async def publish(
        self,
        uow: AsyncUnitOfWork,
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
        return await uow.events.insert_idempotent(
            event_id=event_id,
            user_id=user_id,
            device_id=device_id,
            category=category,
            event_type=event_type,
            source=source,
            sequence_number=sequence_number,
            payload=payload,
            occurred_at=occurred_at,
        )
