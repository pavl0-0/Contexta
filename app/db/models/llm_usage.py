from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.enums import LlmCallStatus, pg_enum


class LlmUsageLog(Base):
    """Privacy-preserving telemetry for LLM calls, quotas, and BO-5 cost monitoring."""

    __tablename__ = "llm_usage_logs"
    __table_args__ = (
        CheckConstraint("input_tokens >= 0", name="llm_input_tokens_non_neg"),
        CheckConstraint("output_tokens >= 0", name="llm_output_tokens_non_neg"),
        CheckConstraint("latency_ms >= 0", name="llm_latency_non_neg"),
        CheckConstraint("estimated_cost_usd >= 0", name="llm_cost_non_neg"),
        Index("ix_llm_usage_logs_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    intent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("intents.id", ondelete="SET NULL"),
        nullable=True,
    )
    provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="gemini", server_default="gemini"
    )
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[LlmCallStatus] = mapped_column(
        pg_enum(LlmCallStatus, "llm_call_status_enum"), nullable=False
    )
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    estimated_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(10, 6), nullable=False, default=Decimal("0"), server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
