from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.enums import ChangeSource, IntentType, ProposalStatus, pg_enum


class ChangeProposal(Base):
    """Mandatory change approval workflow state machine & permanent audit history (MF-5, BR-F-03)."""

    __tablename__ = "change_proposals"
    __table_args__ = (
        CheckConstraint(
            "target_task_version IS NULL OR target_task_version >= 1",
            name="proposal_target_version_positive",
        ),
        Index("ix_change_proposals_user_status_expires", "user_id", "status", "expires_at"),
        Index("ix_change_proposals_user_created", "user_id", "created_at"),
        Index("ix_change_proposals_target_task", "target_task_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    intent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("intents.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_task_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[ChangeSource] = mapped_column(
        pg_enum(ChangeSource, "change_source_enum"), nullable=False
    )
    intent_type: Mapped[IntentType] = mapped_column(
        pg_enum(IntentType, "intent_type_enum"), nullable=False
    )
    original_request_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    previous_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    proposed_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    applied_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    field_confidences: Mapped[dict[str, float]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    uncertain_fields: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    status: Mapped[ProposalStatus] = mapped_column(
        pg_enum(ProposalStatus, "proposal_status_enum"),
        nullable=False,
        default=ProposalStatus.PENDING,
        server_default="pending",
    )
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    supersedes_proposal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("change_proposals.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
