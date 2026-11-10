from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.enums import AggregatePeriod, pg_enum


class ExecutionAggregate(Base):
    """Daily and weekly execution aggregates per user and context profile (MF-7, BR-COMP-02..03)."""

    __tablename__ = "execution_aggregates"
    __table_args__ = (
        CheckConstraint("period_end >= period_start", name="aggregate_period_bounds"),
        CheckConstraint("tasks_created >= 0", name="agg_tasks_created_non_neg"),
        CheckConstraint("tasks_completed >= 0", name="agg_tasks_completed_non_neg"),
        CheckConstraint("tasks_with_deadline >= 0", name="agg_tasks_with_deadline_non_neg"),
        CheckConstraint("tasks_completed_on_time >= 0", name="agg_tasks_on_time_non_neg"),
        CheckConstraint(
            "on_time_rate_pct IS NULL OR on_time_rate_pct BETWEEN 0 AND 100",
            name="agg_on_time_rate_bounds",
        ),
        CheckConstraint(
            "profile_duration_seconds >= 0",
            name="agg_profile_duration_non_neg",
        ),
        Index(
            "uq_exec_agg_user_profile_period",
            "user_id",
            "profile_id",
            "period_type",
            "period_start",
            unique=True,
            postgresql_where=text("profile_id IS NOT NULL"),
        ),
        Index(
            "uq_exec_agg_user_total_period",
            "user_id",
            "period_type",
            "period_start",
            unique=True,
            postgresql_where=text("profile_id IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("context_profiles.id", ondelete="SET NULL"),
        nullable=True,
    )
    period_type: Mapped[AggregatePeriod] = mapped_column(
        pg_enum(AggregatePeriod, "aggregate_period_enum"), nullable=False
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    tasks_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    tasks_completed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    tasks_with_deadline: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    tasks_completed_on_time: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    on_time_rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    profile_duration_seconds: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    proposals_total: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    proposals_approved: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    proposals_rejected: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    avg_approval_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
