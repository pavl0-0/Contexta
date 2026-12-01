from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.adapters.event_publisher import EventPublisher
from app.core.exceptions import DomainValidationError, NotFoundError, VersionConflictError
from app.db.models.enums import (
    ChangeSource,
    EventCategory,
    IntentStatus,
    IntentType,
    NotificationPolicy,
    TaskPriority,
    TaskStatus,
)
from app.db.models.intent import Intent
from app.db.models.task import Subtask, Task
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.services.reminder_calculator import calculate_reminder_at, compute_next_occurrence


def snapshot_task_fields(task: Task) -> dict[str, Any]:
    """Serialize mutable task fields for ChangeProposal diffs and conflict comparison."""
    return {
        "profile_id": str(task.profile_id),
        "title": task.title,
        "description": task.description,
        "status": task.status.value,
        "priority": task.priority.value,
        "due_at": task.due_at.isoformat() if task.due_at else None,
        "lead_time_minutes": task.lead_time_minutes,
        "recurrence_rule": task.recurrence_rule,
        "version": task.version,
    }


class TaskService:
    """Task and subtask management with BR-F-01, BR-A-01, BR-COMP-01, and RRULE recurrence."""

    def __init__(self, event_publisher: EventPublisher) -> None:
        self._event_publisher = event_publisher

    async def list_tasks(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        profile_id: uuid.UUID | None = None,
        active_profile_only: bool = False,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        due_from: datetime | None = None,
        due_to: datetime | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        resolved_profile_id = profile_id
        if active_profile_only and resolved_profile_id is None:
            active = await uow.profiles.get_active_for_user(user_id)
            if active is not None:
                resolved_profile_id = active.id
        return await uow.tasks.list_filtered(
            user_id=user_id,
            profile_id=resolved_profile_id,
            status=status,
            priority=priority,
            due_from=due_from,
            due_to=due_to,
            search=search,
            limit=limit,
            offset=offset,
        )

    async def get_task(
        self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID, task_id: uuid.UUID
    ) -> Task:
        task = await uow.tasks.get_by_id_for_user(task_id, user_id)
        if task is None:
            raise NotFoundError("Task not found.")
        return task

    async def create_task_direct(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        title: str,
        description: str | None = None,
        profile_id: uuid.UUID | None = None,
        priority: TaskPriority = TaskPriority.MEDIUM,
        due_at: datetime | None = None,
        lead_time_minutes: int = 30,
        recurrence_rule: str | None = None,
        source: ChangeSource = ChangeSource.WEB,
        task_id: uuid.UUID | None = None,
        record_intent: bool = True,
        commit: bool = True,
    ) -> Task:
        now = datetime.now(UTC)
        profile = (
            await uow.profiles.get_by_id_for_user(profile_id, user.id)
            if profile_id is not None
            else await uow.profiles.get_active_for_user(user.id)
        )
        if profile is None:
            raise DomainValidationError(
                "Task must belong to an existing context profile (BR-F-01).",
                error_code="PROFILE_REQUIRED",
            )

        clean_title = title.strip()
        if not clean_title:
            raise DomainValidationError("Task title must not be empty.")

        reminder_at = calculate_reminder_at(
            due_at=due_at,
            lead_time_minutes=lead_time_minutes,
            priority=priority,
            quiet_hours_start=profile.quiet_hours_start,
            quiet_hours_end=profile.quiet_hours_end,
            user_timezone=user.timezone,
            notification_policy=profile.notification_policy,
        )

        task = await uow.tasks.create(
            Task(
                id=task_id or uuid.uuid4(),
                user_id=user.id,
                profile_id=profile.id,
                title=clean_title,
                description=description,
                status=TaskStatus.TODO,
                priority=priority,
                due_at=due_at,
                lead_time_minutes=lead_time_minutes,
                reminder_at=reminder_at,
                recurrence_rule=recurrence_rule,
                version=1,
            )
        )

        if record_intent:
            await uow.intents.create(
                Intent(
                    user_id=user.id,
                    intent_type=IntentType.CREATE_TASK,
                    source=source,
                    structured_payload=snapshot_task_fields(task),
                    target_task_id=task.id,
                    target_profile_id=profile.id,
                    requires_approval=False,
                    execution_status=IntentStatus.APPLIED_DIRECTLY,
                )
            )

        await self._event_publisher.publish(
            uow,
            event_id=uuid.uuid4(),
            user_id=user.id,
            category=EventCategory.USER,
            event_type="task.created",
            source=source,
            occurred_at=now,
            payload={"task_id": str(task.id), "profile_id": str(profile.id), "version": task.version},
        )
        if commit:
            await uow.commit()
        return task

    async def update_task_direct(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        task_id: uuid.UUID,
        updates: dict[str, Any],
        expected_version: int | None = None,
        source: ChangeSource = ChangeSource.WEB,
        record_intent: bool = True,
        commit: bool = True,
    ) -> Task:
        now = datetime.now(UTC)
        task = await uow.tasks.get_for_update(task_id, user.id)
        if task is None:
            raise NotFoundError("Task not found.")

        if expected_version is not None and task.version != expected_version:
            raise VersionConflictError(
                f"Task version mismatch: expected {expected_version}, current is {task.version}.",
                extra={"current_version": task.version, "expected_version": expected_version},
            )

        target_profile = None
        if "profile_id" in updates and updates["profile_id"] is not None:
            pid = (
                updates["profile_id"]
                if isinstance(updates["profile_id"], uuid.UUID)
                else uuid.UUID(str(updates["profile_id"]))
            )
            target_profile = await uow.profiles.get_by_id_for_user(pid, user.id)
            if target_profile is None:
                raise NotFoundError("Target context profile not found.")
            task.profile_id = target_profile.id
        else:
            target_profile = await uow.profiles.get_by_id_for_user(task.profile_id, user.id)

        old_due = task.due_at
        if "title" in updates and updates["title"] is not None:
            clean_title = str(updates["title"]).strip()
            if not clean_title:
                raise DomainValidationError("Task title must not be empty.")
            task.title = clean_title
        if "description" in updates:
            task.description = updates["description"]
        if "status" in updates and updates["status"] is not None:
            new_status = (
                updates["status"]
                if isinstance(updates["status"], TaskStatus)
                else TaskStatus(str(updates["status"]))
            )
            task.status = new_status
            if new_status == TaskStatus.DONE and task.completed_at is None:
                task.completed_at = now
            elif new_status != TaskStatus.DONE:
                task.completed_at = None
        if "priority" in updates and updates["priority"] is not None:
            task.priority = (
                updates["priority"]
                if isinstance(updates["priority"], TaskPriority)
                else TaskPriority(str(updates["priority"]))
            )
        if "due_at" in updates:
            due_val = updates["due_at"]
            if isinstance(due_val, str):
                due_val = datetime.fromisoformat(due_val.replace("Z", "+00:00"))
            task.due_at = due_val
        if "lead_time_minutes" in updates and updates["lead_time_minutes"] is not None:
            task.lead_time_minutes = int(updates["lead_time_minutes"])
        if "recurrence_rule" in updates:
            task.recurrence_rule = updates["recurrence_rule"]

        task.reminder_at = calculate_reminder_at(
            due_at=task.due_at,
            lead_time_minutes=task.lead_time_minutes,
            priority=task.priority,
            quiet_hours_start=target_profile.quiet_hours_start if target_profile else None,
            quiet_hours_end=target_profile.quiet_hours_end if target_profile else None,
            user_timezone=user.timezone,
            notification_policy=(
                target_profile.notification_policy if target_profile else NotificationPolicy.NORMAL
            ),
        )
        task.version += 1
        task.updated_at = now
        await uow.flush()

        event_type = (
            "task.postponed"
            if (old_due is not None and task.due_at is not None and task.due_at > old_due)
            else "task.updated"
        )
        intent_type = (
            IntentType.RESCHEDULE_TASK
            if ("due_at" in updates and len(updates) == 1)
            else IntentType.UPDATE_TASK
        )
        if record_intent:
            await uow.intents.create(
                Intent(
                    user_id=user.id,
                    intent_type=intent_type,
                    source=source,
                    structured_payload=snapshot_task_fields(task),
                    target_task_id=task.id,
                    target_profile_id=task.profile_id,
                    requires_approval=False,
                    execution_status=IntentStatus.APPLIED_DIRECTLY,
                )
            )

        await self._event_publisher.publish(
            uow,
            event_id=uuid.uuid4(),
            user_id=user.id,
            category=EventCategory.USER,
            event_type=event_type,
            source=source,
            occurred_at=now,
            payload={"task_id": str(task.id), "version": task.version},
        )
        if commit:
            await uow.commit()
            await uow.session.refresh(task, attribute_names=["subtasks"])
        return task

    async def complete_task_direct(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        task_id: uuid.UUID,
        expected_version: int | None = None,
        source: ChangeSource = ChangeSource.WEB,
        record_intent: bool = True,
        commit: bool = True,
    ) -> tuple[Task, Task | None]:
        """Complete a task and automatically schedule next occurrence if recurrence_rule is set."""
        now = datetime.now(UTC)
        task = await uow.tasks.get_for_update(task_id, user.id)
        if task is None:
            raise NotFoundError("Task not found.")
        if expected_version is not None and task.version != expected_version:
            raise VersionConflictError(
                f"Task version mismatch: expected {expected_version}, current is {task.version}.",
                extra={"current_version": task.version, "expected_version": expected_version},
            )

        task.status = TaskStatus.DONE
        task.completed_at = now
        task.version += 1
        task.updated_at = now
        await uow.flush()

        next_task: Task | None = None
        if task.recurrence_rule:
            next_due = compute_next_occurrence(
                due_at=task.due_at,
                recurrence_rule=task.recurrence_rule,
                reference_time_utc=now,
            )
            if next_due is not None:
                next_task = await self.create_task_direct(
                    uow,
                    user=user,
                    title=task.title,
                    description=task.description,
                    profile_id=task.profile_id,
                    priority=task.priority,
                    due_at=next_due,
                    lead_time_minutes=task.lead_time_minutes,
                    recurrence_rule=task.recurrence_rule,
                    source=source,
                    record_intent=False,
                    commit=False,
                )

        if record_intent:
            await uow.intents.create(
                Intent(
                    user_id=user.id,
                    intent_type=IntentType.COMPLETE_TASK,
                    source=source,
                    structured_payload={"task_id": str(task.id), "next_task_id": str(next_task.id) if next_task else None},
                    target_task_id=task.id,
                    target_profile_id=task.profile_id,
                    requires_approval=False,
                    execution_status=IntentStatus.APPLIED_DIRECTLY,
                )
            )

        await self._event_publisher.publish(
            uow,
            event_id=uuid.uuid4(),
            user_id=user.id,
            category=EventCategory.USER,
            event_type="task.completed",
            source=source,
            occurred_at=now,
            payload={
                "task_id": str(task.id),
                "version": task.version,
                "on_time": bool(task.due_at and now <= task.due_at),
                "next_task_id": str(next_task.id) if next_task else None,
            },
        )
        if commit:
            await uow.commit()
            await uow.session.refresh(task, attribute_names=["subtasks"])
        return task, next_task

    async def soft_delete_task_direct(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        task_id: uuid.UUID,
        expected_version: int | None = None,
        source: ChangeSource = ChangeSource.WEB,
        record_intent: bool = True,
        commit: bool = True,
    ) -> Task:
        """Soft-delete a task while preserving all change_proposals audit history (BR-F-03)."""
        now = datetime.now(UTC)
        task = await uow.tasks.get_for_update(task_id, user.id)
        if task is None:
            raise NotFoundError("Task not found.")
        if expected_version is not None and task.version != expected_version:
            raise VersionConflictError(
                f"Task version mismatch: expected {expected_version}, current is {task.version}.",
                extra={"current_version": task.version, "expected_version": expected_version},
            )

        task.deleted_at = now
        task.version += 1
        task.updated_at = now
        await uow.flush()

        if record_intent:
            await uow.intents.create(
                Intent(
                    user_id=user.id,
                    intent_type=IntentType.DELETE_TASK,
                    source=source,
                    structured_payload={"task_id": str(task.id)},
                    target_task_id=task.id,
                    target_profile_id=task.profile_id,
                    requires_approval=False,
                    execution_status=IntentStatus.APPLIED_DIRECTLY,
                )
            )

        await self._event_publisher.publish(
            uow,
            event_id=uuid.uuid4(),
            user_id=user.id,
            category=EventCategory.USER,
            event_type="task.deleted",
            source=source,
            occurred_at=now,
            payload={"task_id": str(task.id), "version": task.version},
        )
        if commit:
            await uow.commit()
        return task

    # --- Subtasks ---
    async def add_subtask(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        task_id: uuid.UUID,
        title: str,
        position: int | None = None,
    ) -> Subtask:
        task = await uow.tasks.get_by_id_for_user(task_id, user_id)
        if task is None:
            raise NotFoundError("Task not found.")
        pos = position if position is not None else len(task.subtasks)
        subtask = await uow.tasks.create_subtask(
            Subtask(task_id=task.id, title=title.strip(), position=pos)
        )
        await uow.commit()
        return subtask

    async def update_subtask(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        task_id: uuid.UUID,
        subtask_id: uuid.UUID,
        title: str | None = None,
        is_completed: bool | None = None,
        position: int | None = None,
    ) -> Subtask:
        subtask = await uow.tasks.get_subtask_for_user(subtask_id, task_id, user_id)
        if subtask is None:
            raise NotFoundError("Subtask not found.")
        if title is not None:
            subtask.title = title.strip()
        if is_completed is not None:
            subtask.is_completed = is_completed
        if position is not None:
            subtask.position = position
        await uow.commit()
        await uow.session.refresh(subtask)
        return subtask

    async def delete_subtask(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        task_id: uuid.UUID,
        subtask_id: uuid.UUID,
    ) -> None:
        subtask = await uow.tasks.get_subtask_for_user(subtask_id, task_id, user_id)
        if subtask is None:
            raise NotFoundError("Subtask not found.")
        await uow.tasks.delete_subtask(subtask.id)
        await uow.commit()
