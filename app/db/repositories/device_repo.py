from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, func, select

from app.db.models.device import DeskDevice, DevicePairingCode
from app.db.models.enums import DeviceStatus
from app.db.repositories.base import BaseRepository


class DeviceRepository(BaseRepository):
    """Persistence operations for ESP32 desk modules and one-time pairing codes."""

    async def create_pairing_code(self, pairing_code: DevicePairingCode) -> DevicePairingCode:
        self.session.add(pairing_code)
        await self.session.flush()
        return pairing_code

    async def get_pairing_code_by_hash(self, code_hash: str) -> DevicePairingCode | None:
        stmt = (
            select(DevicePairingCode)
            .where(DevicePairingCode.code_hash == code_hash)
            .with_for_update()
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def count_for_user(self, user_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(DeskDevice)
            .where(DeskDevice.user_id == user_id, DeskDevice.status != DeviceStatus.REVOKED)
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def count_all_by_status(self) -> dict[str, int]:
        stmt = select(DeskDevice.status, func.count()).group_by(DeskDevice.status)
        rows = (await self.session.execute(stmt)).all()
        return {str(status.value): int(cnt) for status, cnt in rows}

    async def get_by_id(self, device_id: uuid.UUID) -> DeskDevice | None:
        return await self.session.get(DeskDevice, device_id)

    async def get_by_id_for_user(
        self, device_id: uuid.UUID, user_id: uuid.UUID
    ) -> DeskDevice | None:
        stmt = select(DeskDevice).where(
            DeskDevice.id == device_id, DeskDevice.user_id == user_id
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_hardware_uid(self, hardware_uid: str) -> DeskDevice | None:
        stmt = select(DeskDevice).where(DeskDevice.hardware_uid == hardware_uid)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_token_hash(self, token_hash: str) -> DeskDevice | None:
        stmt = select(DeskDevice).where(DeskDevice.token_hash == token_hash)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_for_user(self, user_id: uuid.UUID) -> list[DeskDevice]:
        stmt = (
            select(DeskDevice)
            .where(DeskDevice.user_id == user_id)
            .order_by(DeskDevice.created_at.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_all_paginated(
        self, *, limit: int, offset: int, status: DeviceStatus | None = None
    ) -> tuple[list[DeskDevice], int]:
        count_stmt = select(func.count()).select_from(DeskDevice)
        stmt = select(DeskDevice).order_by(DeskDevice.created_at.desc())
        if status is not None:
            count_stmt = count_stmt.where(DeskDevice.status == status)
            stmt = stmt.where(DeskDevice.status == status)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        items = list((await self.session.execute(stmt.limit(limit).offset(offset))).scalars().all())
        return items, total

    async def create_device(self, device: DeskDevice) -> DeskDevice:
        self.session.add(device)
        await self.session.flush()
        return device

    async def delete_device(self, device_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        result = await self.session.execute(
            delete(DeskDevice).where(DeskDevice.id == device_id, DeskDevice.user_id == user_id)
        )
        await self.session.flush()
        return (result.rowcount or 0) > 0

    async def touch_seen(
        self,
        device: DeskDevice,
        *,
        seen_at: datetime,
        seq_num: int | None = None,
        lux: float | None = None,
        is_present: bool | None = None,
    ) -> None:
        device.last_seen_at = seen_at
        if seq_num is not None and seq_num > device.last_seq_num:
            device.last_seq_num = seq_num
        if lux is not None:
            device.last_lux = lux
        if is_present is not None:
            device.is_user_present = is_present
        await self.session.flush()
