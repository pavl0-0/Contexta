from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select

from app.db.models.aggregate import ExecutionAggregate
from app.db.models.enums import AggregatePeriod
from app.db.repositories.base import BaseRepository


class AggregateRepository(BaseRepository):
    """Persistence operations for daily and weekly execution aggregates (MF-7, MF-13)."""

    async def upsert(
        self,
        *,
        user_id: uuid.UUID,
        profile_id: uuid.UUID | None,
        period_type: AggregatePeriod,
        period_start: date,
        period_end: date,
        tasks_created: int,
        tasks_completed: int,
        tasks_with_deadline: int,
        tasks_completed_on_time: int,
        on_time_rate_pct: Decimal | None,
        profile_duration_seconds: int,
        proposals_total: int,
        proposals_approved: int,
        proposals_rejected: int,
        avg_approval_seconds: float | None,
        calculated_at: datetime,
    ) -> ExecutionAggregate:
        filters = [
            ExecutionAggregate.user_id == user_id,
            ExecutionAggregate.period_type == period_type,
            ExecutionAggregate.period_start == period_start,
        ]
        if profile_id is None:
            filters.append(ExecutionAggregate.profile_id.is_(None))
        else:
            filters.append(ExecutionAggregate.profile_id == profile_id)

        existing = (
            await self.session.execute(select(ExecutionAggregate).where(*filters))
        ).scalar_one_or_none()

        if existing is None:
            agg = ExecutionAggregate(
                user_id=user_id,
                profile_id=profile_id,
                period_type=period_type,
                period_start=period_start,
                period_end=period_end,
                tasks_created=tasks_created,
                tasks_completed=tasks_completed,
                tasks_with_deadline=tasks_with_deadline,
                tasks_completed_on_time=tasks_completed_on_time,
                on_time_rate_pct=on_time_rate_pct,
                profile_duration_seconds=profile_duration_seconds,
                proposals_total=proposals_total,
                proposals_approved=proposals_approved,
                proposals_rejected=proposals_rejected,
                avg_approval_seconds=avg_approval_seconds,
                calculated_at=calculated_at,
            )
            self.session.add(agg)
            await self.session.flush()
            return agg

        existing.period_end = period_end
        existing.tasks_created = tasks_created
        existing.tasks_completed = tasks_completed
        existing.tasks_with_deadline = tasks_with_deadline
        existing.tasks_completed_on_time = tasks_completed_on_time
        existing.on_time_rate_pct = on_time_rate_pct
        existing.profile_duration_seconds = profile_duration_seconds
        existing.proposals_total = proposals_total
        existing.proposals_approved = proposals_approved
        existing.proposals_rejected = proposals_rejected
        existing.avg_approval_seconds = avg_approval_seconds
        existing.calculated_at = calculated_at
        await self.session.flush()
        return existing

    async def list_for_user(
        self,
        *,
        user_id: uuid.UUID,
        period_type: AggregatePeriod | None = None,
        profile_id: uuid.UUID | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> list[ExecutionAggregate]:
        filters = [ExecutionAggregate.user_id == user_id]
        if period_type is not None:
            filters.append(ExecutionAggregate.period_type == period_type)
        if profile_id is not None:
            filters.append(ExecutionAggregate.profile_id == profile_id)
        if from_date is not None:
            filters.append(ExecutionAggregate.period_start >= from_date)
        if to_date is not None:
            filters.append(ExecutionAggregate.period_end <= to_date)
        stmt = (
            select(ExecutionAggregate)
            .where(*filters)
            .order_by(ExecutionAggregate.period_start.desc(), ExecutionAggregate.profile_id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())
