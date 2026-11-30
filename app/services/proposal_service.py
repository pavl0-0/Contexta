from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.adapters.event_publisher import EventPublisher
from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    DomainValidationError,
    NotFoundError,
    ProposalExpiredError,
    UncertainFieldsError,
    VersionConflictError,
)
from app.db.models.enums import (
    ChangeSource,
    EventCategory,
    IntentType,
    ProposalStatus,
    TaskPriority,
)
from app.db.models.proposal import ChangeProposal
from app.db.models.task import Task
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.services.system_settings_service import SystemSettingsService
from app.services.task_service import TaskService, snapshot_task_fields


@dataclass(frozen=True)
class ApprovalExecutionResult:
    proposal: ChangeProposal
    task: Task | None
    next_recurring_task: Task | None = None


class ProposalService:
    """Mandatory change approval workflow state machine (MF-5, BR-C-01, BR-C-03, BR-A-01, BR-I-01).

    Allowed transitions:
        pending -> expired (after 24h TTL, BR-C-03)
        pending -> rejected (permanent history, BR-F-03)
        pending -> conflicted (task.version mismatch -> auto-creates new pending proposal, BR-A-01)
        pending -> approved -> applied (atomic task mutation + version++, BR-C-01, BR-A-01)
    """

    def __init__(
        self,
        *,
        settings: Settings,
        task_service: TaskService,
        event_publisher: EventPublisher,
        system_settings: SystemSettingsService | None = None,
    ) -> None:
        self._settings = settings
        self._task_service = task_service
        self._event_publisher = event_publisher
        self._system_settings = system_settings or SystemSettingsService(settings)

    async def list_proposals(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        status: ProposalStatus | None = None,
        source: ChangeSource | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ChangeProposal], int]:
        now = datetime.now(UTC)
        expired_count = await uow.proposals.expire_overdue_for_user(user_id, now)
        if expired_count > 0:
            await uow.commit()
        return await uow.proposals.list_filtered(
            user_id=user_id,
            status=status,
            source=source,
            from_dt=from_dt,
            to_dt=to_dt,
            search=search,
            limit=limit,
            offset=offset,
        )

    async def get_proposal(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID, proposal_id: uuid.UUID
    ) -> ChangeProposal:
        proposal = await uow.proposals.get_by_id_for_user(proposal_id, user_id)
        if proposal is None:
            raise NotFoundError("Change proposal not found.")
        now = datetime.now(UTC)
        if proposal.status == ProposalStatus.PENDING and proposal.expires_at <= now:
            proposal.status = ProposalStatus.EXPIRED
            proposal.updated_at = now
            await uow.commit()
            await uow.session.refresh(proposal)
        return proposal

    async def approve_proposal(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        proposal_id: uuid.UUID,
        overrides: dict[str, Any] | None = None,
        confirmed_uncertain_fields: list[str] | None = None,
        decision_reason: str | None = None,
    ) -> ApprovalExecutionResult:
        now = datetime.now(UTC)
        proposal = await uow.proposals.get_for_update(proposal_id, user.id)
        if proposal is None:
            raise NotFoundError("Change proposal not found.")

        # Guard 1: Check 24h expiration (BR-C-03)
        if proposal.status == ProposalStatus.PENDING and proposal.expires_at <= now:
            proposal.status = ProposalStatus.EXPIRED
            proposal.updated_at = now
            await uow.commit()
            raise ProposalExpiredError(
                "This change proposal expired after 24 hours and can no longer be applied (BR-C-03).",
                extra={"proposal_id": str(proposal.id), "expired_at": proposal.expires_at.isoformat()},
            )

        # Guard 2: Verify current state is strictly pending
        if proposal.status != ProposalStatus.PENDING:
            raise ConflictError(
                f"Cannot approve proposal in state '{proposal.status.value}'. Only 'pending' proposals can be approved.",
                error_code="INVALID_PROPOSAL_TRANSITION",
                extra={"current_status": proposal.status.value},
            )

        # Guard 3: Verify low-confidence uncertain fields (< 0.7) are explicitly confirmed or edited (BR-I-01)
        override_map = dict(overrides or {})
        confirmed_set = set(confirmed_uncertain_fields or [])
        unconfirmed = [
            field
            for field in (proposal.uncertain_fields or [])
            if field not in override_map and field not in confirmed_set
        ]
        if unconfirmed:
            raise UncertainFieldsError(
                "One-tap approval blocked: uncertain fields with confidence < 0.7 must be explicitly "
                "confirmed or corrected before applying (BR-I-01).",
                extra={"unconfirmed_fields": unconfirmed},
            )

        merged_payload = {**proposal.proposed_payload, **override_map}

        # Apply according to intent type with optimistic concurrency verification (BR-A-01)
        task: Task | None = None
        next_recurring: Task | None = None

        if proposal.intent_type == IntentType.CREATE_TASK:
            # Transition: pending -> approved
            proposal.status = ProposalStatus.APPROVED
            await uow.flush()

            due_at_val = merged_payload.get("due_at")
            if isinstance(due_at_val, str):
                due_at_val = datetime.fromisoformat(due_at_val.replace("Z", "+00:00"))
            raw_pid = merged_payload.get("profile_id")
            profile_uuid = uuid.UUID(str(raw_pid)) if raw_pid else None
            raw_priority = merged_payload.get("priority", TaskPriority.MEDIUM.value)
            priority_enum = (
                raw_priority
                if isinstance(raw_priority, TaskPriority)
                else TaskPriority(str(raw_priority))
            )

            task = await self._task_service.create_task_direct(
                uow,
                user=user,
                title=str(merged_payload.get("title", "")),
                description=merged_payload.get("description"),
                profile_id=profile_uuid,
                priority=priority_enum,
                due_at=due_at_val,
                lead_time_minutes=int(merged_payload.get("lead_time_minutes", 30)),
                recurrence_rule=merged_payload.get("recurrence_rule"),
                source=proposal.source,
                record_intent=False,
                commit=False,
            )
            proposal.target_task_id = task.id
            proposal.target_task_version = task.version
            applied_payload = snapshot_task_fields(task)

        else:
            if proposal.target_task_id is None:
                raise DomainValidationError("Proposal is missing target_task_id.")
            target_task = await uow.tasks.get_for_update(proposal.target_task_id, user.id)
            if target_task is None:
                raise NotFoundError("Target task no longer exists.")

            # Optimistic concurrency check (BR-A-01)
            if (
                proposal.target_task_version is not None
                and target_task.version != proposal.target_task_version
            ):
                proposal.status = ProposalStatus.CONFLICTED
                proposal.decided_by_user_id = user.id
                proposal.decided_at = now
                proposal.decision_reason = (
                    f"Version conflict: proposal expected v{proposal.target_task_version}, "
                    f"current task is v{target_task.version}."
                )
                proposal.updated_at = now

                ttl_hours = await self._system_settings.get_int(uow, "proposal_ttl_hours")
                followup = await uow.proposals.create(
                    ChangeProposal(
                        user_id=user.id,
                        intent_id=proposal.intent_id,
                        target_task_id=target_task.id,
                        target_task_version=target_task.version,
                        source=proposal.source,
                        intent_type=proposal.intent_type,
                        original_request_text=proposal.original_request_text,
                        previous_payload=snapshot_task_fields(target_task),
                        proposed_payload=merged_payload,
                        field_confidences=proposal.field_confidences,
                        uncertain_fields=proposal.uncertain_fields,
                        status=ProposalStatus.PENDING,
                        expires_at=now + timedelta(hours=ttl_hours),
                        supersedes_proposal_id=proposal.id,
                    )
                )
                await self._event_publisher.publish(
                    uow,
                    event_id=uuid.uuid4(),
                    user_id=user.id,
                    category=EventCategory.COMMAND,
                    event_type="command.proposal_conflicted",
                    source=proposal.source,
                    occurred_at=now,
                    payload={
                        "conflicted_proposal_id": str(proposal.id),
                        "followup_proposal_id": str(followup.id),
                        "expected_version": proposal.target_task_version,
                        "current_version": target_task.version,
                    },
                )
                await uow.commit()
                raise VersionConflictError(
                    "Target task was modified since this proposal was created (BR-A-01). "
                    "Proposal marked as conflicted and a fresh pending proposal with current values was created.",
                    extra={
                        "conflicted_proposal_id": str(proposal.id),
                        "followup_proposal_id": str(followup.id),
                        "expected_version": proposal.target_task_version,
                        "current_version": target_task.version,
                    },
                )

            # Transition: pending -> approved
            proposal.status = ProposalStatus.APPROVED
            await uow.flush()

            if proposal.intent_type in (IntentType.UPDATE_TASK, IntentType.RESCHEDULE_TASK):
                task = await self._task_service.update_task_direct(
                    uow,
                    user=user,
                    task_id=target_task.id,
                    updates=merged_payload,
                    expected_version=target_task.version,
                    source=proposal.source,
                    record_intent=False,
                    commit=False,
                )
                applied_payload = snapshot_task_fields(task)
            elif proposal.intent_type == IntentType.COMPLETE_TASK:
                task, next_recurring = await self._task_service.complete_task_direct(
                    uow,
                    user=user,
                    task_id=target_task.id,
                    expected_version=target_task.version,
                    source=proposal.source,
                    record_intent=False,
                    commit=False,
                )
                applied_payload = snapshot_task_fields(task)
            elif proposal.intent_type == IntentType.DELETE_TASK:
                task = await self._task_service.soft_delete_task_direct(
                    uow,
                    user=user,
                    task_id=target_task.id,
                    expected_version=target_task.version,
                    source=proposal.source,
                    record_intent=False,
                    commit=False,
                )
                applied_payload = {"deleted": True, "deleted_at": task.deleted_at.isoformat() if task.deleted_at else None}
            else:
                raise DomainValidationError(
                    f"Unsupported proposal intent_type '{proposal.intent_type.value}'."
                )

        # Transition: approved -> applied
        proposal.status = ProposalStatus.APPLIED
        proposal.applied_payload = applied_payload
        proposal.decided_by_user_id = user.id
        proposal.decided_at = now
        proposal.decision_reason = decision_reason
        proposal.updated_at = now

        await self._event_publisher.publish(
            uow,
            event_id=uuid.uuid4(),
            user_id=user.id,
            category=EventCategory.COMMAND,
            event_type="command.proposal_applied",
            source=proposal.source,
            occurred_at=now,
            payload={
                "proposal_id": str(proposal.id),
                "intent_type": proposal.intent_type.value,
                "target_task_id": str(task.id) if task else None,
                "new_version": task.version if task else None,
            },
        )
        await uow.commit()
        await uow.session.refresh(proposal)
        if task is not None:
            await uow.session.refresh(task, attribute_names=["subtasks"])
        return ApprovalExecutionResult(
            proposal=proposal, task=task, next_recurring_task=next_recurring
        )

    async def reject_proposal(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        proposal_id: uuid.UUID,
        reason: str | None = None,
    ) -> ChangeProposal:
        now = datetime.now(UTC)
        proposal = await uow.proposals.get_for_update(proposal_id, user.id)
        if proposal is None:
            raise NotFoundError("Change proposal not found.")

        if proposal.status == ProposalStatus.PENDING and proposal.expires_at <= now:
            proposal.status = ProposalStatus.EXPIRED
            proposal.updated_at = now
            await uow.commit()
            raise ProposalExpiredError("Proposal has already expired (BR-C-03).")

        if proposal.status != ProposalStatus.PENDING:
            raise ConflictError(
                f"Cannot reject proposal in state '{proposal.status.value}'.",
                error_code="INVALID_PROPOSAL_TRANSITION",
            )

        proposal.status = ProposalStatus.REJECTED
        proposal.decided_by_user_id = user.id
        proposal.decided_at = now
        proposal.decision_reason = reason
        proposal.updated_at = now

        await self._event_publisher.publish(
            uow,
            event_id=uuid.uuid4(),
            user_id=user.id,
            category=EventCategory.COMMAND,
            event_type="command.proposal_rejected",
            source=proposal.source,
            occurred_at=now,
            payload={"proposal_id": str(proposal.id), "reason": reason},
        )
        await uow.commit()
        await uow.session.refresh(proposal)
        return proposal
