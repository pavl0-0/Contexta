from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    QuotaExceededError,
)
from app.core.security import generate_device_token, generate_pairing_code, sha256_hex
from app.db.models.device import DeskDevice, DevicePairingCode
from app.db.models.enums import DeviceStatus
from app.db.uow import AsyncUnitOfWork
from app.services.system_settings_service import SystemSettingsService


@dataclass(frozen=True)
class PairingCodeResult:
    code: str
    device_name: str
    expires_at: datetime


@dataclass(frozen=True)
class DevicePairResult:
    device: DeskDevice
    device_token: str


class DeviceService:
    """ESP32 desk module pairing, configuration, and revocation (MF-1, MF-11, BR-C-02)."""

    def __init__(
        self, settings: Settings, *, system_settings: SystemSettingsService | None = None
    ) -> None:
        self._settings = settings
        self._system_settings = system_settings or SystemSettingsService(settings)

    async def generate_pairing_code(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID, device_name: str = "Contexta Desk"
    ) -> PairingCodeResult:
        max_devices = await self._system_settings.get_int(uow, "max_devices_per_user")
        count = await uow.devices.count_for_user(user_id)
        if count >= max_devices:
            raise QuotaExceededError(
                f"Maximum of {max_devices} desk modules per user reached.",
                error_code="MAX_DEVICES_REACHED",
            )

        code, code_hash = generate_pairing_code()
        expires_at = datetime.now(UTC) + timedelta(
            minutes=self._settings.pairing_code_expire_minutes
        )
        await uow.devices.create_pairing_code(
            DevicePairingCode(
                user_id=user_id,
                code_hash=code_hash,
                device_name=device_name.strip(),
                expires_at=expires_at,
            )
        )
        await uow.commit()
        return PairingCodeResult(code=code, device_name=device_name.strip(), expires_at=expires_at)

    async def pair_device(
        self,
        uow: AsyncUnitOfWork,
        *,
        pairing_code: str,
        hardware_uid: str,
        firmware_version: str = "1.0.0",
    ) -> DevicePairResult:
        now = datetime.now(UTC)
        code_record = await uow.devices.get_pairing_code_by_hash(sha256_hex(pairing_code.strip()))
        if code_record is None or code_record.used_at is not None or code_record.expires_at <= now:
            raise AuthenticationError(
                "Invalid, used, or expired pairing code.",
                error_code="INVALID_PAIRING_CODE",
            )

        clean_uid = hardware_uid.strip()
        existing = await uow.devices.get_by_hardware_uid(clean_uid)
        if existing is not None and existing.user_id != code_record.user_id:
            raise ConflictError(
                "This hardware module is already paired with another account.",
                error_code="DEVICE_ALREADY_PAIRED",
            )

        raw_token, token_hash = generate_device_token()
        if existing is not None:
            existing.name = code_record.device_name
            existing.firmware_version = firmware_version
            existing.token_hash = token_hash
            existing.token_scope = "context:write"
            existing.status = DeviceStatus.ACTIVE
            existing.last_seen_at = now
            device = existing
        else:
            max_devices = await self._system_settings.get_int(uow, "max_devices_per_user")
            count = await uow.devices.count_for_user(code_record.user_id)
            if count >= max_devices:
                raise QuotaExceededError(
                    f"Maximum of {max_devices} desk modules per user reached.",
                    error_code="MAX_DEVICES_REACHED",
                )
            device = await uow.devices.create_device(
                DeskDevice(
                    user_id=code_record.user_id,
                    name=code_record.device_name,
                    hardware_uid=clean_uid,
                    firmware_version=firmware_version,
                    token_hash=token_hash,
                    token_scope="context:write",
                    status=DeviceStatus.ACTIVE,
                    last_seen_at=now,
                )
            )

        code_record.used_at = now
        await uow.commit()
        await uow.session.refresh(device)
        return DevicePairResult(device=device, device_token=raw_token)

    async def list_devices(self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID) -> list[DeskDevice]:
        return await uow.devices.list_for_user(user_id)

    async def update_device(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        device_id: uuid.UUID,
        name: str | None = None,
        light_threshold_lux: float | None = None,
        inactivity_timeout_minutes: int | None = None,
    ) -> DeskDevice:
        device = await uow.devices.get_by_id_for_user(device_id, user_id)
        if device is None:
            raise NotFoundError("Desk device not found.")
        if name is not None:
            device.name = name.strip()
        if light_threshold_lux is not None:
            device.light_threshold_lux = light_threshold_lux
        if inactivity_timeout_minutes is not None:
            device.inactivity_timeout_minutes = inactivity_timeout_minutes
        await uow.commit()
        await uow.session.refresh(device)
        return device

    async def revoke_device(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID, device_id: uuid.UUID
    ) -> DeskDevice:
        device = await uow.devices.get_by_id_for_user(device_id, user_id)
        if device is None:
            raise NotFoundError("Desk device not found.")
        device.status = DeviceStatus.REVOKED
        await uow.commit()
        await uow.session.refresh(device)
        return device

    async def delete_device(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID, device_id: uuid.UUID
    ) -> None:
        deleted = await uow.devices.delete_device(device_id, user_id)
        if not deleted:
            raise NotFoundError("Desk device not found.")
        await uow.commit()
