from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.core.exceptions import DomainValidationError, NotFoundError
from app.db.models.admin import AdminAuditLog
from app.db.uow import AsyncUnitOfWork


@dataclass(frozen=True)
class SettingSpec:
    key: str
    value_type: str
    description: str
    min_value: float
    max_value: float
    default_attr: str


@dataclass(frozen=True)
class ResolvedSetting:
    key: str
    value: int | float | bool | str
    default_value: int | float | bool | str
    is_overridden: bool
    value_type: str
    min_value: float
    max_value: float
    description: str
    updated_by_user_id: uuid.UUID | None = None
    updated_at: datetime | None = None


SETTING_SPECS: dict[str, SettingSpec] = {
    "llm_confidence_threshold": SettingSpec(
        key="llm_confidence_threshold",
        value_type="float",
        description="Confidence threshold below which draft fields require explicit confirmation (BR-I-01).",
        min_value=0.5,
        max_value=0.95,
        default_attr="llm_confidence_threshold",
    ),
    "proposal_ttl_hours": SettingSpec(
        key="proposal_ttl_hours",
        value_type="int",
        description="Lifetime in hours for pending change proposals before automatic expiration (BR-C-03).",
        min_value=1,
        max_value=168,
        default_attr="proposal_ttl_hours",
    ),
    "free_max_profiles": SettingSpec(
        key="free_max_profiles",
        value_type="int",
        description="Maximum number of context profiles allowed on the Free subscription tier.",
        min_value=1,
        max_value=10,
        default_attr="free_max_profiles",
    ),
    "free_monthly_llm_quota": SettingSpec(
        key="free_monthly_llm_quota",
        value_type="int",
        description="Monthly AI voice structuring request quota for Free tier users.",
        min_value=5,
        max_value=500,
        default_attr="free_monthly_llm_quota",
    ),
    "max_devices_per_user": SettingSpec(
        key="max_devices_per_user",
        value_type="int",
        description="Maximum active ESP32 desk modules paired per user account.",
        min_value=1,
        max_value=10,
        default_attr="max_devices_per_user",
    ),
    "event_archive_days": SettingSpec(
        key="event_archive_days",
        value_type="int",
        description="Retention age in days after which raw domain events are marked for cold archival (MF-7).",
        min_value=30,
        max_value=365,
        default_attr="event_archive_days",
    ),
    "monthly_cost_budget_per_user_usd": SettingSpec(
        key="monthly_cost_budget_per_user_usd",
        value_type="float",
        description="Target monthly LLM cost ceiling per active user in USD (BO-5).",
        min_value=0.05,
        max_value=5.0,
        default_attr="monthly_cost_budget_per_user_usd",
    ),
}


class SystemSettingsService:
    """Dynamic runtime governance of business-rule parameters with DB persistence and audit trail."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _default_for(self, spec: SettingSpec) -> int | float:
        return getattr(self._settings, spec.default_attr)

    def _resolve_from_record(
        self, spec: SettingSpec, row: Any | None
    ) -> ResolvedSetting:
        default_val = self._default_for(spec)
        if row is None or "value" not in (row.value_json or {}):
            return ResolvedSetting(
                key=spec.key,
                value=default_val,
                default_value=default_val,
                is_overridden=False,
                value_type=spec.value_type,
                min_value=spec.min_value,
                max_value=spec.max_value,
                description=spec.description,
                updated_by_user_id=None,
                updated_at=None,
            )
        raw = row.value_json["value"]
        val = int(raw) if spec.value_type == "int" else float(raw)
        return ResolvedSetting(
            key=spec.key,
            value=val,
            default_value=default_val,
            is_overridden=True,
            value_type=spec.value_type,
            min_value=spec.min_value,
            max_value=spec.max_value,
            description=spec.description,
            updated_by_user_id=row.updated_by_user_id,
            updated_at=row.updated_at,
        )

    async def get_value(self, uow: AsyncUnitOfWork, key: str) -> int | float | bool | str:
        spec = SETTING_SPECS.get(key)
        if spec is None:
            raise NotFoundError(f"Unknown system setting '{key}'.", error_code="SETTING_NOT_FOUND")
        row = await uow.admin.get_setting(key)
        return self._resolve_from_record(spec, row).value

    async def get_int(self, uow: AsyncUnitOfWork, key: str) -> int:
        return int(await self.get_value(uow, key))

    async def get_float(self, uow: AsyncUnitOfWork, key: str) -> float:
        return float(await self.get_value(uow, key))

    async def list_all(self, uow: AsyncUnitOfWork) -> list[ResolvedSetting]:
        rows = {row.key: row for row in await uow.admin.list_settings()}
        return [
            self._resolve_from_record(spec, rows.get(key))
            for key, spec in sorted(SETTING_SPECS.items())
        ]

    async def update_setting(
        self,
        uow: AsyncUnitOfWork,
        *,
        key: str,
        value: Any,
        admin_user_id: uuid.UUID,
        reason: str | None = None,
        request_id: str | None = None,
    ) -> ResolvedSetting:
        spec = SETTING_SPECS.get(key)
        if spec is None:
            raise NotFoundError(f"Unknown system setting '{key}'.", error_code="SETTING_NOT_FOUND")

        if isinstance(value, bool):
            raise DomainValidationError(
                f"Setting '{key}' expects {spec.value_type}, not boolean.",
                error_code="INVALID_SETTING_VALUE",
            )

        try:
            if spec.value_type == "int":
                if isinstance(value, float) and not value.is_integer():
                    raise ValueError("Non-integer float provided for integer setting")
                coerced: int | float = int(value)
            else:
                coerced = float(value)
        except (TypeError, ValueError) as exc:
            raise DomainValidationError(
                f"Setting '{key}' expects a valid {spec.value_type}.",
                error_code="INVALID_SETTING_VALUE",
            ) from exc

        if coerced < spec.min_value or coerced > spec.max_value:
            raise DomainValidationError(
                f"Setting '{key}' must be between {spec.min_value} and {spec.max_value}.",
                error_code="INVALID_SETTING_VALUE",
            )

        now = datetime.now(UTC)
        existing_row = await uow.admin.get_setting(key)
        prev_val = self._resolve_from_record(spec, existing_row).value

        updated_row = await uow.admin.upsert_setting(
            key=key,
            value_json={"value": coerced},
            value_type=spec.value_type,
            description=spec.description,
            updated_by_user_id=admin_user_id,
            updated_at=now,
        )
        await uow.admin.create_audit_log(
            AdminAuditLog(
                admin_user_id=admin_user_id,
                action="system.setting_updated",
                target_type="system_setting",
                target_id=key,
                old_value={"value": prev_val},
                new_value={"value": coerced},
                reason=reason,
                request_id=request_id,
            )
        )
        await uow.commit()
        return self._resolve_from_record(spec, updated_row)
