from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.enums import ChangeSource, IntentStatus, IntentType, pg_enum


class Intent(Base):
    """Unified intent object for every user, voice, device, or sync request (MF-3)."""

    __tablename__ = "intents"
    __table_args__ = (Index("ix_intents_user_created_at", "user_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    intent_type: Mapped[IntentType] = mapped_column(
        pg_enum(IntentType, "intent_type_enum"), nullable=False
    )
    source: Mapped[ChangeSource] = mapped_column(
        pg_enum(ChangeSource, "change_source_enum"), nullable=False
    )
    raw_input: Mapped[str | None] = mapped_column(Text, nullable=True)
    structured_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    target_task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("context_profiles.id", ondelete="SET NULL"),
        nullable=True,
    )
    requires_approval: Mapped[bool] = mapped_column(Boolean, nullable=False)
    execution_status: Mapped[IntentStatus] = mapped_column(
        pg_enum(IntentStatus, "intent_status_enum"),
        nullable=False,
        default=IntentStatus.RECEIVED,
        server_default="received",
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
