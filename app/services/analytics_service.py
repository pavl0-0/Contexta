from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from app.core.config import Settings
from app.db.models.aggregate import ExecutionAggregate
from app.db.models.enums import AggregatePeriod, ProposalStatus, TaskStatus
from app.db.uow import AsyncUnitOfWork
from app.services.system_settings_service import SystemSettingsService


class AnalyticsService:
    """Batch and on-demand execution aggregate calculation (MF-7, MF-13, BR-COMP-02, BR-COMP-03)."""

    def __init__(
        self, settings: Settings, *, system_settings: SystemSettingsService | None = None
    ) -> None:
        self._settings = settings
        self._system_settings = system_settings or SystemSettingsService(settings)

    async def recalculate_period(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        period_type: AggregatePeriod,
        period_start: date,
        reference_now: datetime | None = None,
        commit: bool = True,
    ) -> list[ExecutionAggregate]:
        now = reference_now or datetime.now(UTC)
        period_end = (
            period_start
            if period_type == AggregatePeriod.DAILY
            else period_start + timedelta(days=6)
        )
        window_start = datetime.combine(period_start, time.min, tzinfo=UTC)
        window_end = datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=UTC)
        close_at = min(now, window_end)

        profiles = await uow.profiles.list_for_user(user_id)
        intervals = await uow.profiles.list_intervals_overlapping(
            user_id=user_id, window_start=window_start, window_end=window_end
        )
        tasks = await uow.tasks.list_for_period_analytics(
            user_id=user_id, window_start=window_start, window_end=window_end
        )
        proposals = await uow.proposals.list_in_period(
            user_id=user_id, window_start=window_start, window_end=window_end
        )

        # BR-COMP-02: Profile_Time = sum(Deactivation_Time_i - Activation_Time_i); open intervals closed at close_at
        duration_by_profile: dict[uuid.UUID, int] = {p.id: 0 for p in profiles}
        for iv in intervals:
            start = max(iv.activated_at, window_start)
            end = min(iv.deactivated_at or close_at, window_end)
            if end > start:
                duration_by_profile[iv.profile_id] = (
                    duration_by_profile.get(iv.profile_id, 0) + int((end - start).total_seconds())
                )

        def compute_task_metrics(subset: list) -> tuple[int, int, int, int, Decimal | None]:
            created_cnt = sum(1 for t in subset if window_start <= t.created_at < window_end)
            completed_cnt = sum(
                1
                for t in subset
                if t.status == TaskStatus.DONE
                and t.completed_at is not None
                and window_start <= t.completed_at < window_end
            )
            # BR-COMP-03: denominator contains ONLY tasks with a due_at in the period
            due_tasks = [
                t for t in subset if t.due_at is not None and window_start <= t.due_at < window_end
            ]
            with_deadline = len(due_tasks)
            on_time = sum(
                1
                for t in due_tasks
                if t.status == TaskStatus.DONE
                and t.completed_at is not None
                and t.completed_at <= t.due_at
            )
            rate: Decimal | None = None
            if with_deadline > 0:
                rate = (Decimal(on_time) * Decimal(100) / Decimal(with_deadline)).quantize(
                    Decimal("0.01")
                )
            return created_cnt, completed_cnt, with_deadline, on_time, rate

        # Proposal approval metrics
        decided_durations = [
            (p.decided_at - p.created_at).total_seconds()
            for p in proposals
            if p.decided_at is not None and p.decided_at >= p.created_at
        ]
        avg_approval_sec = (
            round(sum(decided_durations) / len(decided_durations), 2)
            if decided_durations
            else None
        )
        prop_total = len(proposals)
        prop_approved = sum(
            1 for p in proposals if p.status in (ProposalStatus.APPROVED, ProposalStatus.APPLIED)
        )
        prop_rejected = sum(1 for p in proposals if p.status == ProposalStatus.REJECTED)

        saved: list[ExecutionAggregate] = []

        # Per-profile aggregates
        for profile in profiles:
            p_tasks = [t for t in tasks if t.profile_id == profile.id]
            c_cnt, done_cnt, due_cnt, on_time_cnt, rate = compute_task_metrics(p_tasks)
            agg = await uow.aggregates.upsert(
                user_id=user_id,
                profile_id=profile.id,
                period_type=period_type,
                period_start=period_start,
                period_end=period_end,
                tasks_created=c_cnt,
                tasks_completed=done_cnt,
                tasks_with_deadline=due_cnt,
                tasks_completed_on_time=on_time_cnt,
                on_time_rate_pct=rate,
                profile_duration_seconds=duration_by_profile.get(profile.id, 0),
                proposals_total=prop_total,
                proposals_approved=prop_approved,
                proposals_rejected=prop_rejected,
                avg_approval_seconds=avg_approval_sec,
                calculated_at=now,
            )
            saved.append(agg)

        # User-wide total aggregate (profile_id = None)
        c_cnt, done_cnt, due_cnt, on_time_cnt, rate = compute_task_metrics(tasks)
        total_agg = await uow.aggregates.upsert(
            user_id=user_id,
            profile_id=None,
            period_type=period_type,
            period_start=period_start,
            period_end=period_end,
            tasks_created=c_cnt,
            tasks_completed=done_cnt,
            tasks_with_deadline=due_cnt,
            tasks_completed_on_time=on_time_cnt,
            on_time_rate_pct=rate,
            profile_duration_seconds=sum(duration_by_profile.values()),
            proposals_total=prop_total,
            proposals_approved=prop_approved,
            proposals_rejected=prop_rejected,
            avg_approval_seconds=avg_approval_sec,
            calculated_at=now,
        )
        saved.append(total_agg)
        if commit:
            await uow.commit()
        return saved

    async def list_aggregates(
        self,
        uow: AsyncUnitOfWork,
        *,
        user_id: uuid.UUID,
        period_type: AggregatePeriod | None = None,
        profile_id: uuid.UUID | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> list[ExecutionAggregate]:
        return await uow.aggregates.list_for_user(
            user_id=user_id,
            period_type=period_type,
            profile_id=profile_id,
            from_date=from_date,
            to_date=to_date,
        )

    async def archive_expired_events(self, uow: AsyncUnitOfWork, *, commit: bool = True) -> int:
        now = datetime.now(UTC)
        archive_days = await self._system_settings.get_int(uow, "event_archive_days")
        cutoff = now - timedelta(days=archive_days)
        count = await uow.events.mark_archived_before(cutoff, now)
        if commit:
            await uow.commit()
        return count
