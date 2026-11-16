from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.adapters.event_publisher import EventPublisher
from app.db.models.device import DeskDevice
from app.db.models.enums import ChangeSource, EventCategory
from app.db.models.event import DomainEvent
from app.db.uow import AsyncUnitOfWork
from app.services.profile_service import ProfileService


@dataclass(frozen=True)
class ContextEventIngestionResult:
    event: DomainEvent
    deduplicated: bool
    active_profile_id: uuid.UUID | None = None
    presence_inferred: bool | None = None


class EventService:
    """Idempotent context/user/command event ingestion for ESP32 Wi-Fi & Android BLE (MF-6, BR-F-04, BR-A-02, BR-I-03)."""

    def __init__(
        self,
        *,
        event_publisher: EventPublisher,
        profile_service: ProfileService,
    ) -> None:
        self._event_publisher = event_publisher
        self._profile_service = profile_service

    async def ingest_context_event(
        self,
        uow: AsyncUnitOfWork,
        *,
        event_id: uuid.UUID,
        user_id: uuid.UUID,
        event_type: str,
        source: ChangeSource,
        occurred_at: datetime,
        payload: dict[str, Any],
        device: DeskDevice | None = None,
        sequence_number: int | None = None,
        commit: bool = True,
    ) -> ContextEventIngestionResult:
        occurred_utc = (
            occurred_at.astimezone(UTC)
            if occurred_at.tzinfo
            else occurred_at.replace(tzinfo=UTC)
        )

        event, created = await self._event_publisher.publish(
            uow,
            event_id=event_id,
            user_id=user_id,
            device_id=device.id if device else None,
            category=EventCategory.CONTEXT,
            event_type=event_type,
            source=source,
            occurred_at=occurred_utc,
            payload=payload,
            sequence_number=sequence_number,
        )

        if not created:
            # BR-F-04: duplicate delivery via BLE + Wi-Fi -> exact-once idempotency!
            active = await uow.profiles.get_active_for_user(user_id)
            return ContextEventIngestionResult(
                event=event,
                deduplicated=True,
                active_profile_id=active.id if active else None,
                presence_inferred=device.is_user_present if device else None,
            )

        active_profile_id: uuid.UUID | None = None
        presence_inferred: bool | None = device.is_user_present if device else None
        lux_val = float(payload["lux"]) if "lux" in payload and payload["lux"] is not None else None

        # Side effects applied strictly once on first delivery
        if event_type == "context.profile_switched":
            target_profile = None
            if payload.get("profile_id"):
                target_profile = await uow.profiles.get_by_id_for_user(
                    uuid.UUID(str(payload["profile_id"])), user_id
                )
            elif payload.get("button_number") is not None:
                target_profile = await uow.profiles.get_by_button_for_user(
                    user_id, int(payload["button_number"])
                )
            if target_profile is not None:
                # BR-A-02: physical profile switch activates immediately without task approval
                _, activated = await uow.profiles.activate_profile(
                    user_id=user_id,
                    target_profile_id=target_profile.id,
                    source=source,
                    switched_at=occurred_utc,
                )
                if activated is not None:
                    active_profile_id = activated.id
            presence_inferred = True

        elif event_type == "context.presence_detected":
            presence_inferred = True

        elif event_type == "context.presence_lost":
            presence_inferred = False

        elif event_type == "context.light_changed" and lux_val is not None:
            # BR-I-03: ambient light < threshold (default 30 lux) for > inactivity timeout (default 10 min)
            threshold = device.light_threshold_lux if device else 30.0
            timeout_min = device.inactivity_timeout_minutes if device else 10
            inactive_min = float(payload.get("inactive_minutes", 0))
            if lux_val < threshold and inactive_min >= timeout_min:
                presence_inferred = False
                await self._event_publisher.publish(
                    uow,
                    event_id=uuid.uuid4(),
                    user_id=user_id,
                    device_id=device.id if device else None,
                    category=EventCategory.CONTEXT,
                    event_type="context.presence_lost",
                    source=source,
                    occurred_at=occurred_utc,
                    payload={
                        "reason": "low_light_inactivity",
                        "lux": lux_val,
                        "threshold_lux": threshold,
                        "inactive_minutes": inactive_min,
                    },
                )

        if device is not None:
            await uow.devices.touch_seen(
                device,
                seen_at=datetime.now(UTC),
                seq_num=sequence_number,
                lux=lux_val,
                is_present=presence_inferred,
            )

        if active_profile_id is None:
            active = await uow.profiles.get_active_for_user(user_id)
            active_profile_id = active.id if active else None

        if commit:
            await uow.commit()

        return ContextEventIngestionResult(
            event=event,
            deduplicated=False,
            active_profile_id=active_profile_id,
            presence_inferred=presence_inferred,
        )

    async def ingest_context_batch(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        events_input: list[dict[str, Any]],
        device: DeskDevice | None = None,
    ) -> list[ContextEventIngestionResult]:
        """Process ESP32 buffered events strictly in sequence_number order (MF-20, BR-A-03)."""
        ordered = sorted(
            events_input,
            key=lambda item: (
                item.get("sequence_number") if item.get("sequence_number") is not None else 0,
                item["occurred_at"],
            ),
        )
        results: list[ContextEventIngestionResult] = []
        for item in ordered:
            res = await self.ingest_context_event(
                uow,
                event_id=item["event_id"],
                user_id=user_id,
                event_type=item["event_type"],
                source=item["source"],
                occurred_at=item["occurred_at"],
                payload=item.get("payload", {}),
                device=device,
                sequence_number=item.get("sequence_number"),
                commit=False,
            )
            results.append(res)
        await uow.commit()
        return results

    async def list_events(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        category: EventCategory | None = None,
        event_type: str | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[DomainEvent], int]:
        return await uow.events.list_filtered(
            user_id=user_id,
            category=category,
            event_type=event_type,
            from_dt=from_dt,
            to_dt=to_dt,
            limit=limit,
            offset=offset,
        )
