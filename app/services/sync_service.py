from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.adapters.event_publisher import EventPublisher
from app.core.config import Settings
from app.db.models.enums import (
    ChangeSource,
    EventCategory,
    IntentStatus,
    IntentType,
    ProposalStatus,
    TaskPriority,
)
from app.db.models.intent import Intent
from app.db.models.proposal import ChangeProposal
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.services.system_settings_service import SystemSettingsService
from app.services.task_service import TaskService, snapshot_task_fields


@dataclass(frozen=True)
class SyncOperationInput:
    operation_id: uuid.UUID
    intent_type: IntentType
    task_id: uuid.UUID | None
    base_version: int | None
    payload: dict[str, Any]
    client_timestamp: datetime
    client_sequence: int


@dataclass(frozen=True)
class SyncOperationOutcome:
    operation_id: uuid.UUID
    status: str  # "applied" | "conflict_proposal_created" | "skipped_not_found"
    task_id: uuid.UUID | None = None
    new_version: int | None = None
    proposal_id: uuid.UUID | None = None
    detail: str | None = None


class SyncService:
    """Chronological offline outbox synchronization with conflict proposal generation (MF-17, BR-A-03, BR-I-02)."""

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

    async def process_outbox(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        operations: list[SyncOperationInput],
    ) -> list[SyncOperationOutcome]:
        # BR-A-03: strictly preserve chronological creation order
        ordered = sorted(operations, key=lambda op: (op.client_timestamp, op.client_sequence))
        results: list[SyncOperationOutcome] = []
        now = datetime.now(UTC)

        for op in ordered:
            if op.intent_type == IntentType.CREATE_TASK:
                existing = (
                    await uow.tasks.get_by_id_for_user(op.task_id, user.id, include_deleted=True)
                    if op.task_id is not None
                    else None
                )
                if existing is not None:
                    results.append(
                        SyncOperationOutcome(
                            operation_id=op.operation_id,
                            status="applied",
                            task_id=existing.id,
                            new_version=existing.version,
                            detail="Already synchronized (idempotent).",
                        )
                    )
                    continue

                due_val = op.payload.get("due_at")
                if isinstance(due_val, str):
                    due_val = datetime.fromisoformat(due_val.replace("Z", "+00:00"))
                pid = (
                    uuid.UUID(str(op.payload["profile_id"]))
                    if op.payload.get("profile_id")
                    else None
                )
                task = await self._task_service.create_task_direct(
                    uow,
                    user=user,
                    task_id=op.task_id,
                    title=str(op.payload.get("title", "Offline Task")),
                    description=op.payload.get("description"),
                    profile_id=pid,
                    priority=TaskPriority(str(op.payload.get("priority", "medium"))),
                    due_at=due_val,
                    lead_time_minutes=int(op.payload.get("lead_time_minutes", 30)),
                    recurrence_rule=op.payload.get("recurrence_rule"),
                    source=ChangeSource.SYNC,
                    record_intent=True,
                    commit=False,
                )
                results.append(
                    SyncOperationOutcome(
                        operation_id=op.operation_id,
                        status="applied",
                        task_id=task.id,
                        new_version=task.version,
                    )
                )
                continue

            if op.task_id is None:
                results.append(
                    SyncOperationOutcome(
                        operation_id=op.operation_id,
                        status="skipped_not_found",
                        detail="Missing task_id for mutation operation.",
                    )
                )
                continue

            task = await uow.tasks.get_for_update(op.task_id, user.id)
            if task is None:
                results.append(
                    SyncOperationOutcome(
                        operation_id=op.operation_id,
                        status="skipped_not_found",
                        task_id=op.task_id,
                        detail="Task does not exist on server.",
                    )
                )
                continue

            # BR-I-02: Never blindly overwrite when server version diverged! Create Pending ChangeProposal!
            if op.base_version is not None and task.version != op.base_version:
                server_snapshot = snapshot_task_fields(task)
                intent = await uow.intents.create(
                    Intent(
                        user_id=user.id,
                        intent_type=op.intent_type,
                        source=ChangeSource.SYNC,
                        raw_input=f"Offline sync conflict for operation {op.operation_id}",
                        structured_payload=op.payload,
                        target_task_id=task.id,
                        target_profile_id=task.profile_id,
                        requires_approval=True,
                        execution_status=IntentStatus.PROPOSAL_CREATED,
                    )
                )
                ttl_hours = await self._system_settings.get_int(uow, "proposal_ttl_hours")
                proposal = await uow.proposals.create(
                    ChangeProposal(
                        user_id=user.id,
                        intent_id=intent.id,
                        target_task_id=task.id,
                        target_task_version=task.version,
                        source=ChangeSource.SYNC,
                        intent_type=op.intent_type,
                        original_request_text=(
                            f"Offline edit (base v{op.base_version}) conflicted with server v{task.version}"
                        ),
                        previous_payload=server_snapshot,
                        proposed_payload=op.payload,
                        field_confidences={},
                        uncertain_fields=[],
                        status=ProposalStatus.PENDING,
                        expires_at=now + timedelta(hours=ttl_hours),
                    )
                )
                await self._event_publisher.publish(
                    uow,
                    event_id=uuid.uuid4(),
                    user_id=user.id,
                    category=EventCategory.COMMAND,
                    event_type="command.sync_conflict_detected",
                    source=ChangeSource.SYNC,
                    occurred_at=now,
                    payload={
                        "operation_id": str(op.operation_id),
                        "task_id": str(task.id),
                        "base_version": op.base_version,
                        "server_version": task.version,
                        "proposal_id": str(proposal.id),
                    },
                )
                results.append(
                    SyncOperationOutcome(
                        operation_id=op.operation_id,
                        status="conflict_proposal_created",
                        task_id=task.id,
                        new_version=task.version,
                        proposal_id=proposal.id,
                        detail="Sync conflict detected (BR-I-02); pending ChangeProposal created for user decision.",
                    )
                )
                continue

            # Versions match -> apply cleanly in chronological order
            if op.intent_type in (IntentType.UPDATE_TASK, IntentType.RESCHEDULE_TASK):
                updated = await self._task_service.update_task_direct(
                    uow,
                    user=user,
                    task_id=task.id,
                    updates=op.payload,
                    expected_version=task.version,
                    source=ChangeSource.SYNC,
                    record_intent=True,
                    commit=False,
                )
                new_ver = updated.version
            elif op.intent_type == IntentType.COMPLETE_TASK:
                completed, _ = await self._task_service.complete_task_direct(
                    uow,
                    user=user,
                    task_id=task.id,
                    expected_version=task.version,
                    source=ChangeSource.SYNC,
                    record_intent=True,
                    commit=False,
                )
                new_ver = completed.version
            elif op.intent_type == IntentType.DELETE_TASK:
                deleted = await self._task_service.soft_delete_task_direct(
                    uow,
                    user=user,
                    task_id=task.id,
                    expected_version=task.version,
                    source=ChangeSource.SYNC,
                    record_intent=True,
                    commit=False,
                )
                new_ver = deleted.version
            else:
                new_ver = task.version

            results.append(
                SyncOperationOutcome(
                    operation_id=op.operation_id,
                    status="applied",
                    task_id=task.id,
                    new_version=new_ver,
                )
            )

        await uow.commit()
        return results
