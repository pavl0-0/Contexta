from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.db.models.enums import DeviceStatus, NotificationPolicy, TaskPriority, TaskStatus
from app.db.models.task import Task
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.services.reminder_calculator import is_in_quiet_hours


@dataclass(frozen=True)
class FocusTaskItem:
    task: Task
    focus_score: float
    delivery_channel: str
    is_overdue: bool
    score_reasons: list[str]


@dataclass(frozen=True)
class FocusQueueResult:
    generated_at: datetime
    active_profile_id: uuid.UUID | None
    active_profile_name: str | None
    desk_user_present: bool
    in_quiet_hours: bool
    total_open_tasks: int
    items: list[FocusTaskItem]


PRIORITY_WEIGHTS: dict[TaskPriority, float] = {
    TaskPriority.URGENT: 100.0,
    TaskPriority.HIGH: 70.0,
    TaskPriority.MEDIUM: 40.0,
    TaskPriority.LOW: 15.0,
}


class FocusService:
    """Context-aware task prioritization and multimodal notification routing engine."""

    async def build_focus_queue(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        limit: int = 10,
        include_other_profiles: bool = False,
        reference_now: datetime | None = None,
    ) -> FocusQueueResult:
        now = reference_now or datetime.now(UTC)
        profiles = await uow.profiles.list_for_user(user.id)
        profiles_by_id = {p.id: p for p in profiles}
        active_profile = next((p for p in profiles if p.is_active), None)

        devices = await uow.devices.list_for_user(user.id)
        desk_user_present = any(
            d.status == DeviceStatus.ACTIVE and d.is_user_present for d in devices
        )

        filter_profile_id = None if include_other_profiles else (active_profile.id if active_profile else None)
        open_tasks = await uow.tasks.list_open_for_focus(user.id, profile_id=filter_profile_id)

        active_quiet_hours = False
        if active_profile is not None:
            active_quiet_hours = is_in_quiet_hours(
                reference_utc=now,
                quiet_hours_start=active_profile.quiet_hours_start,
                quiet_hours_end=active_profile.quiet_hours_end,
                user_timezone=user.timezone,
            )

        scored: list[FocusTaskItem] = []
        for task in open_tasks:
            reasons: list[str] = []
            score = PRIORITY_WEIGHTS[task.priority]
            reasons.append(f"priority:{task.priority.value}")

            if active_profile is not None and task.profile_id == active_profile.id:
                score += 25.0
                reasons.append("active_profile_match")

            is_overdue = False
            if task.due_at is not None:
                due_utc = task.due_at.astimezone(UTC) if task.due_at.tzinfo else task.due_at.replace(tzinfo=UTC)
                delta_hours = (due_utc - now).total_seconds() / 3600.0
                if delta_hours <= 0:
                    score += 80.0
                    is_overdue = True
                    reasons.append("overdue")
                elif delta_hours <= 4.0:
                    score += 60.0
                    reasons.append("due_within_4h")
                elif delta_hours <= 24.0:
                    score += 35.0
                    reasons.append("due_within_24h")
                elif delta_hours <= 72.0:
                    score += 15.0
                    reasons.append("due_within_72h")
                else:
                    score += 5.0
                    reasons.append("scheduled")

            if task.status == TaskStatus.IN_PROGRESS:
                score += 15.0
                reasons.append("in_progress")

            if task.subtasks:
                completed = sum(1 for s in task.subtasks if s.is_completed)
                progress_bonus = round((completed / len(task.subtasks)) * 10.0, 2)
                if progress_bonus > 0:
                    score += progress_bonus
                    reasons.append("subtasks_progress")

            task_profile = profiles_by_id.get(task.profile_id) or active_profile
            policy = task_profile.notification_policy if task_profile else NotificationPolicy.NORMAL
            task_quiet = (
                is_in_quiet_hours(
                    reference_utc=now,
                    quiet_hours_start=task_profile.quiet_hours_start,
                    quiet_hours_end=task_profile.quiet_hours_end,
                    user_timezone=user.timezone,
                )
                if task_profile is not None
                else False
            )

            delivery_channel = self._resolve_delivery_channel(
                policy=policy,
                priority=task.priority,
                in_quiet_hours=task_quiet,
                desk_user_present=desk_user_present,
            )

            scored.append(
                FocusTaskItem(
                    task=task,
                    focus_score=round(score, 2),
                    delivery_channel=delivery_channel,
                    is_overdue=is_overdue,
                    score_reasons=reasons,
                )
            )

        max_dt = now + timedelta(days=36500)
        scored.sort(
            key=lambda item: (
                -item.focus_score,
                item.task.due_at.astimezone(UTC)
                if item.task.due_at is not None and item.task.due_at.tzinfo is not None
                else (item.task.due_at.replace(tzinfo=UTC) if item.task.due_at is not None else max_dt),
                item.task.created_at,
            )
        )

        return FocusQueueResult(
            generated_at=now,
            active_profile_id=active_profile.id if active_profile else None,
            active_profile_name=active_profile.name if active_profile else None,
            desk_user_present=desk_user_present,
            in_quiet_hours=active_quiet_hours,
            total_open_tasks=len(scored),
            items=scored[:limit],
        )

    @staticmethod
    def _resolve_delivery_channel(
        *,
        policy: NotificationPolicy,
        priority: TaskPriority,
        in_quiet_hours: bool,
        desk_user_present: bool,
    ) -> str:
        """Select notification delivery channel using BR-COMP-01 and BR-I-03."""
        if policy == NotificationPolicy.SILENT:
            return "suppressed_silent"
        if policy == NotificationPolicy.URGENT_ONLY and priority != TaskPriority.URGENT:
            return "suppressed_policy"
        if in_quiet_hours and priority != TaskPriority.URGENT:
            return "deferred_quiet_hours"
        if desk_user_present:
            return "desk_and_mobile"
        return "mobile_only"
