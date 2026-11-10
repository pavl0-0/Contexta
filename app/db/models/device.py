from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.models.enums import DeviceStatus, pg_enum

if TYPE_CHECKING:
    from app.db.models.user import User


class DevicePairingCode(Base):
    """One-time 6-digit pairing code shown in the mobile app for ESP32 registration (MF-1)."""

    __tablename__ = "device_pairing_codes"
    __table_args__ = (Index("ix_device_pairing_codes_user_expires", "user_id", "expires_at"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    device_name: Mapped[str] = mapped_column(
        String(100), nullable=False, default="Contexta Desk", server_default="Contexta Desk"
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="pairing_codes")


class DeskDevice(Base):
    """Paired ESP32 desk module with revocable context:write-only token (MF-1, MF-18..20, BR-C-02)."""

    __tablename__ = "desk_devices"
    __table_args__ = (
        CheckConstraint("token_scope = 'context:write'", name="device_scope_context_write_only"),
        CheckConstraint("light_threshold_lux >= 0", name="light_threshold_non_negative"),
        CheckConstraint(
            "inactivity_timeout_minutes BETWEEN 1 AND 240",
            name="inactivity_timeout_range",
        ),
        CheckConstraint("last_seq_num >= 0", name="last_seq_num_non_negative"),
        Index("ix_desk_devices_user_status", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    hardware_uid: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    firmware_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="1.0.0", server_default="1.0.0"
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    token_scope: Mapped[str] = mapped_column(
        String(64), nullable=False, default="context:write", server_default="context:write"
    )
    status: Mapped[DeviceStatus] = mapped_column(
        pg_enum(DeviceStatus, "device_status_enum"),
        nullable=False,
        default=DeviceStatus.ACTIVE,
        server_default="active",
    )
    light_threshold_lux: Mapped[float] = mapped_column(
        Float, nullable=False, default=30.0, server_default="30.0"
    )
    inactivity_timeout_minutes: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=10, server_default="10"
    )
    last_seq_num: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    is_user_present: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    last_lux: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user: Mapped[User] = relationship(back_populates="devices")
