from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.adapters.event_publisher import EventPublisher
from app.adapters.llm_gateway import LlmGateway
from app.core.config import Settings
from app.core.exceptions import DomainValidationError, NotFoundError, QuotaExceededError
from app.db.models.enums import (
    ChangeSource,
    EventCategory,
    IntentStatus,
    IntentType,
    LlmCallStatus,
    ProposalStatus,
    SubscriptionTier,
    TaskPriority,
)
from app.db.models.intent import Intent
from app.db.models.llm_usage import LlmUsageLog
from app.db.models.proposal import ChangeProposal
from app.db.models.task import Task
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.services.profile_service import ProfileService
from app.services.system_settings_service import SystemSettingsService
from app.services.task_service import TaskService, snapshot_task_fields


@dataclass(frozen=True)
class VoiceStructuringOutcome:
    intent: Intent
    proposal: ChangeProposal
    llm_status: LlmCallStatus
    llm_model: str
    uncertain_fields: list[str]


@dataclass(frozen=True)
class IntentExecutionOutcome:
    intent: Intent
    proposal: ChangeProposal | None = None
    task: Task | None = None
    active_profile_id: uuid.UUID | None = None


class IntentService:
    """Unified intent pipeline (MF-3) and Voice LLM structuring (MF-8, MF-9, BR-C-01, BR-C-04)."""

    def __init__(
        self,
        *,
        settings: Settings,
        llm_gateway: LlmGateway,
        task_service: TaskService,
        profile_service: ProfileService,
        event_publisher: EventPublisher,
        system_settings: SystemSettingsService | None = None,
    ) -> None:
        self._settings = settings
        self._llm_gateway = llm_gateway
        self._task_service = task_service
        self._profile_service = profile_service
        self._event_publisher = event_publisher
        self._system_settings = system_settings or SystemSettingsService(settings)

    async def structure_voice_request(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        transcript: str,
        active_profile_id: uuid.UUID | None = None,
    ) -> VoiceStructuringOutcome:
        now = datetime.now(UTC)

        # Enforce monthly LLM quota for Free tier (configurable via system_settings)
        if user.subscription_tier == SubscriptionTier.FREE:
            monthly_quota = await self._system_settings.get_int(uow, "free_monthly_llm_quota")
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            used = await uow.llm_usage.count_user_calls_since(user.id, month_start)
            if used >= monthly_quota:
                await uow.llm_usage.create(
                    LlmUsageLog(
                        user_id=user.id,
                        provider="gemini",
                        model_name=self._settings.gemini_model,
                        prompt_version="voice_structurer_v1.0",
                        status=LlmCallStatus.QUOTA_EXCEEDED,
                    )
                )
                await uow.commit()
                raise QuotaExceededError(
                    f"Monthly AI voice draft quota ({monthly_quota}) exceeded for Free tier.",
                    error_code="LLM_QUOTA_EXCEEDED",
                )

        profiles = await uow.profiles.list_for_user(user.id)
        active_profile = (
            next((p for p in profiles if p.id == active_profile_id), None)
            if active_profile_id is not None
            else next((p for p in profiles if p.is_active), None)
        )
        if active_profile is None and profiles:
            active_profile = profiles[0]
        if active_profile is None:
            raise DomainValidationError("User has no context profiles configured (BR-F-01).")

        # Call LLM Gateway strictly respecting BR-C-04 (transcript + date + tz + profile names ONLY)
        llm_result = await self._llm_gateway.structure_voice_request(
            transcript=transcript,
            current_datetime_utc=now,
            user_timezone=user.timezone,
            profile_names=[p.name for p in profiles],
        )
        out = llm_result.output

        # Server-side validation & profile resolution (BR-F-01)
        matched_profile = active_profile
        if out.profile_name:
            found = next(
                (p for p in profiles if p.name.lower() == out.profile_name.strip().lower()),
                None,
            )
            if found is not None:
                matched_profile = found

        parsed_due_iso: str | None = None
        if out.due_at_iso:
            try:
                parsed_dt = datetime.fromisoformat(out.due_at_iso.replace("Z", "+00:00"))
                if parsed_dt.tzinfo is None:
                    parsed_dt = parsed_dt.replace(tzinfo=UTC)
                parsed_due_iso = parsed_dt.astimezone(UTC).isoformat()
            except ValueError:
                parsed_due_iso = None

        # Resolve target task for update/reschedule/complete/delete intents (MF-9)
        target_task: Task | None = None
        if out.intent_type in (
            IntentType.UPDATE_TASK,
            IntentType.RESCHEDULE_TASK,
            IntentType.COMPLETE_TASK,
            IntentType.DELETE_TASK,
        ) and out.target_task_hint:
            target_task = await uow.tasks.find_by_title_fragment(user.id, out.target_task_hint)

        # Build proposed_payload
        proposed_payload: dict[str, Any] = {}
        if out.intent_type == IntentType.CREATE_TASK:
            proposed_payload = {
                "title": (out.title or transcript.strip())[:255],
                "description": out.description,
                "profile_id": str(matched_profile.id),
                "profile_name": matched_profile.name,
                "priority": (out.priority or TaskPriority.MEDIUM).value,
                "due_at": parsed_due_iso,
                "lead_time_minutes": 30,
                "recurrence_rule": out.recurrence_rule,
            }
        elif out.intent_type == IntentType.RESCHEDULE_TASK:
            proposed_payload = {"due_at": parsed_due_iso}
        elif out.intent_type == IntentType.UPDATE_TASK:
            if out.title:
                proposed_payload["title"] = out.title[:255]
            if out.description is not None:
                proposed_payload["description"] = out.description
            if out.priority is not None:
                proposed_payload["priority"] = out.priority.value
            if parsed_due_iso is not None:
                proposed_payload["due_at"] = parsed_due_iso
            if out.profile_name:
                proposed_payload["profile_id"] = str(matched_profile.id)
        elif out.intent_type == IntentType.COMPLETE_TASK:
            proposed_payload = {"status": "done"}
        elif out.intent_type == IntentType.DELETE_TASK:
            proposed_payload = {"deleted": True}
        else:
            proposed_payload = {"profile_id": str(matched_profile.id), "profile_name": matched_profile.name}

        # Compute uncertain fields where confidence < dynamic threshold (BR-I-01)
        conf_threshold = await self._system_settings.get_float(uow, "llm_confidence_threshold")
        ttl_hours = await self._system_settings.get_int(uow, "proposal_ttl_hours")
        field_aliases = {
            "due_at_iso": "due_at",
            "profile_name": "profile_id",
        }
        confidences: dict[str, float] = {}
        for raw_field, score_val in out.field_confidences.items():
            canonical_field = field_aliases.get(raw_field, raw_field)
            clamped = round(max(0.0, min(1.0, float(score_val))), 3)
            if canonical_field in confidences:
                confidences[canonical_field] = min(confidences[canonical_field], clamped)
            else:
                confidences[canonical_field] = clamped
        uncertain_fields = sorted(
            field for field, score in confidences.items() if score < conf_threshold
        )

        # Respect user's configurable transcript retention policy (0 = never stored, CR-6)
        stored_transcript = None if user.transcript_retention_days == 0 else transcript.strip()

        intent = await uow.intents.create(
            Intent(
                user_id=user.id,
                intent_type=out.intent_type,
                source=ChangeSource.VOICE,
                raw_input=stored_transcript,
                structured_payload=proposed_payload,
                target_task_id=target_task.id if target_task else None,
                target_profile_id=matched_profile.id,
                requires_approval=True,
                execution_status=IntentStatus.PROPOSAL_CREATED,
            )
        )

        # BR-C-01: Voice/LLM NEVER writes to tasks directly — always creates Pending ChangeProposal!
        proposal = await uow.proposals.create(
            ChangeProposal(
                user_id=user.id,
                intent_id=intent.id,
                target_task_id=target_task.id if target_task else None,
                target_task_version=target_task.version if target_task else None,
                source=ChangeSource.VOICE,
                intent_type=out.intent_type,
                original_request_text=stored_transcript,
                previous_payload=snapshot_task_fields(target_task) if target_task else None,
                proposed_payload=proposed_payload,
                field_confidences=confidences,
                uncertain_fields=uncertain_fields,
                status=ProposalStatus.PENDING,
                expires_at=now + timedelta(hours=ttl_hours),
            )
        )

        await uow.llm_usage.create(
            LlmUsageLog(
                user_id=user.id,
                intent_id=intent.id,
                provider=llm_result.provider,
                model_name=llm_result.model_name,
                prompt_version=llm_result.prompt_version,
                status=llm_result.status,
                input_tokens=llm_result.input_tokens,
                output_tokens=llm_result.output_tokens,
                latency_ms=llm_result.latency_ms,
                estimated_cost_usd=llm_result.estimated_cost_usd,
            )
        )

        await self._event_publisher.publish(
            uow,
            event_id=uuid.uuid4(),
            user_id=user.id,
            category=EventCategory.COMMAND,
            event_type="command.voice_proposal_created",
            source=ChangeSource.VOICE,
            occurred_at=now,
            payload={
                "intent_id": str(intent.id),
                "proposal_id": str(proposal.id),
                "intent_type": out.intent_type.value,
                "llm_status": llm_result.status.value,
                "uncertain_fields": uncertain_fields,
            },
        )
        await uow.commit()
        return VoiceStructuringOutcome(
            intent=intent,
            proposal=proposal,
            llm_status=llm_result.status,
            llm_model=llm_result.model_name,
            uncertain_fields=uncertain_fields,
        )

    async def submit_intent(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        intent_type: IntentType,
        source: ChangeSource,
        payload: dict[str, Any],
        raw_input: str | None = None,
        target_task_id: uuid.UUID | None = None,
        target_profile_id: uuid.UUID | None = None,
        field_confidences: dict[str, float] | None = None,
    ) -> IntentExecutionOutcome:
        """Unified intent handler (MF-3): direct manual owner actions apply immediately;
        all AI/device/sync task mutations ALWAYS require ChangeProposal approval (BR-C-01)."""
        now = datetime.now(UTC)

        # Profile switching does not modify tasks -> executes immediately (BR-A-02)
        if intent_type == IntentType.SWITCH_PROFILE:
            pid = target_profile_id or (
                uuid.UUID(str(payload["profile_id"])) if payload.get("profile_id") else None
            )
            if pid is None:
                raise DomainValidationError("target_profile_id is required for switch_profile.")
            profile = await self._profile_service.activate_profile(
                uow, user_id=user.id, profile_id=pid, source=source, commit=False
            )
            intent = await uow.intents.create(
                Intent(
                    user_id=user.id,
                    intent_type=intent_type,
                    source=source,
                    raw_input=raw_input,
                    structured_payload=payload,
                    target_profile_id=profile.id,
                    requires_approval=False,
                    execution_status=IntentStatus.APPLIED_DIRECTLY,
                )
            )
            await uow.commit()
            return IntentExecutionOutcome(intent=intent, active_profile_id=profile.id)

        requires_approval = source in (ChangeSource.VOICE, ChangeSource.DEVICE, ChangeSource.SYNC)
        if requires_approval:
            target_task: Task | None = None
            if target_task_id is not None:
                target_task = await uow.tasks.get_by_id_for_user(target_task_id, user.id)
                if target_task is None:
                    raise NotFoundError("Target task not found.")

            conf_threshold = await self._system_settings.get_float(uow, "llm_confidence_threshold")
            ttl_hours = await self._system_settings.get_int(uow, "proposal_ttl_hours")
            conf = field_confidences or {}
            uncertain = sorted(
                k for k, v in conf.items() if float(v) < conf_threshold
            )
            intent = await uow.intents.create(
                Intent(
                    user_id=user.id,
                    intent_type=intent_type,
                    source=source,
                    raw_input=raw_input,
                    structured_payload=payload,
                    target_task_id=target_task.id if target_task else None,
                    target_profile_id=target_profile_id,
                    requires_approval=True,
                    execution_status=IntentStatus.PROPOSAL_CREATED,
                )
            )
            proposal = await uow.proposals.create(
                ChangeProposal(
                    user_id=user.id,
                    intent_id=intent.id,
                    target_task_id=target_task.id if target_task else None,
                    target_task_version=target_task.version if target_task else None,
                    source=source,
                    intent_type=intent_type,
                    original_request_text=raw_input,
                    previous_payload=snapshot_task_fields(target_task) if target_task else None,
                    proposed_payload=payload,
                    field_confidences=conf,
                    uncertain_fields=uncertain,
                    status=ProposalStatus.PENDING,
                    expires_at=now + timedelta(hours=ttl_hours),
                )
            )
            await uow.commit()
            return IntentExecutionOutcome(intent=intent, proposal=proposal)

        # Manual owner action in Web/Mobile client -> treated as approved by definition (BR-C-01)
        if intent_type == IntentType.CREATE_TASK:
            due_val = payload.get("due_at")
            if isinstance(due_val, str):
                due_val = datetime.fromisoformat(due_val.replace("Z", "+00:00"))
            task = await self._task_service.create_task_direct(
                uow,
                user=user,
                title=str(payload.get("title", "")),
                description=payload.get("description"),
                profile_id=target_profile_id
                or (uuid.UUID(str(payload["profile_id"])) if payload.get("profile_id") else None),
                priority=TaskPriority(str(payload.get("priority", "medium"))),
                due_at=due_val,
                lead_time_minutes=int(payload.get("lead_time_minutes", 30)),
                recurrence_rule=payload.get("recurrence_rule"),
                source=source,
                record_intent=False,
                commit=False,
            )
        elif intent_type in (IntentType.UPDATE_TASK, IntentType.RESCHEDULE_TASK):
            if target_task_id is None:
                raise DomainValidationError("target_task_id is required.")
            task = await self._task_service.update_task_direct(
                uow,
                user=user,
                task_id=target_task_id,
                updates=payload,
                source=source,
                record_intent=False,
                commit=False,
            )
        elif intent_type == IntentType.COMPLETE_TASK:
            if target_task_id is None:
                raise DomainValidationError("target_task_id is required.")
            task, _ = await self._task_service.complete_task_direct(
                uow,
                user=user,
                task_id=target_task_id,
                source=source,
                record_intent=False,
                commit=False,
            )
        elif intent_type == IntentType.DELETE_TASK:
            if target_task_id is None:
                raise DomainValidationError("target_task_id is required.")
            task = await self._task_service.soft_delete_task_direct(
                uow,
                user=user,
                task_id=target_task_id,
                source=source,
                record_intent=False,
                commit=False,
            )
        else:
            raise DomainValidationError(f"Unsupported intent type '{intent_type}'.")

        intent = await uow.intents.create(
            Intent(
                user_id=user.id,
                intent_type=intent_type,
                source=source,
                raw_input=raw_input,
                structured_payload=payload,
                target_task_id=task.id,
                target_profile_id=task.profile_id,
                requires_approval=False,
                execution_status=IntentStatus.APPLIED_DIRECTLY,
            )
        )
        await uow.commit()
        return IntentExecutionOutcome(intent=intent, task=task)

    async def list_intents(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        intent_type: IntentType | None = None,
        source: ChangeSource | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Intent], int]:
        return await uow.intents.list_for_user(
            user_id=user_id,
            intent_type=intent_type,
            source=source,
            limit=limit,
            offset=offset,
        )
