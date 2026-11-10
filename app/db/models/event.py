from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.enums import ChangeSource, EventCategory, pg_enum


class DomainEvent(Base):
    """Append-only deduplicated event log for user, context, and command streams (MF-6, BR-F-04)."""

    __tablename__ = "domain_events"
    __table_args__ = (
        Index("ix_domain_events_user_occurred", "user_id", "occurred_at"),
        Index("ix_domain_events_user_category_occurred", "user_id", "category", "occurred_at"),
        Index(
            "ix_domain_events_unarchived_occurred",
            "occurred_at",
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("desk_devices.id", ondelete="SET NULL"),
        nullable=True,
    )
    category: Mapped[EventCategory] = mapped_column(
        pg_enum(EventCategory, "event_category_enum"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[ChangeSource] = mapped_column(
        pg_enum(ChangeSource, "change_source_enum"), nullable=False
    )
    sequence_number: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
