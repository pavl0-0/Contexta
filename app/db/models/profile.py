from __future__ import annotations

import uuid
from datetime import datetime, time
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.models.enums import ChangeSource, NotificationPolicy, pg_enum

if TYPE_CHECKING:
    from app.db.models.task import Task
    from app.db.models.user import User


class ContextProfile(Base):
    """User working context profile with DB-enforced single active profile per user (MF-4, BR-F-02)."""

    __tablename__ = "context_profiles"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_context_profiles_user_name"),
        CheckConstraint(
            "physical_button_number IS NULL OR physical_button_number BETWEEN 1 AND 4",
            name="physical_button_range",
        ),
        CheckConstraint(
            "color_hex ~ '^#[0-9A-Fa-f]{6}$'",
            name="color_hex_format",
        ),
        Index(
            "uq_context_profiles_one_active_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("is_active = TRUE"),
        ),
        Index(
            "uq_context_profiles_button_per_user",
            "user_id",
            "physical_button_number",
            unique=True,
            postgresql_where=text("physical_button_number IS NOT NULL"),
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
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    color_hex: Mapped[str] = mapped_column(
        String(7), nullable=False, default="#3B82F6", server_default="#3B82F6"
    )
    physical_button_number: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    notification_policy: Mapped[NotificationPolicy] = mapped_column(
        pg_enum(NotificationPolicy, "notification_policy_enum"),
        nullable=False,
        default=NotificationPolicy.NORMAL,
        server_default="normal",
    )
    quiet_hours_start: Mapped[time | None] = mapped_column(Time, nullable=True)
    quiet_hours_end: Mapped[time | None] = mapped_column(Time, nullable=True)
    working_hours_start: Mapped[time | None] = mapped_column(Time, nullable=True)
    working_hours_end: Mapped[time | None] = mapped_column(Time, nullable=True)
    filter_rules: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    ambient_behavior: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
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

    user: Mapped[User] = relationship(back_populates="profiles")
    tasks: Mapped[list[Task]] = relationship(back_populates="profile")
    activity_intervals: Mapped[list[ProfileActivityInterval]] = relationship(
        back_populates="profile", cascade="all, delete-orphan"
    )


class ProfileActivityInterval(Base):
    """Activation/deactivation intervals for exact profile duration calculation (BR-COMP-02)."""

    __tablename__ = "profile_activity_intervals"
    __table_args__ = (
        CheckConstraint(
            "deactivated_at IS NULL OR deactivated_at >= activated_at",
            name="deactivated_after_activated",
        ),
        Index(
            "uq_profile_intervals_one_open_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("deactivated_at IS NULL"),
        ),
        Index("ix_profile_activity_intervals_user_activated", "user_id", "activated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("context_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source: Mapped[ChangeSource] = mapped_column(
        pg_enum(ChangeSource, "change_source_enum"),
        nullable=False,
        default=ChangeSource.WEB,
        server_default="web",
    )

    profile: Mapped[ContextProfile] = relationship(back_populates="activity_intervals")
