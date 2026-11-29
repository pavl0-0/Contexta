from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.db.models.enums import LlmCallStatus
from app.db.models.llm_usage import LlmUsageLog
from app.db.repositories.base import BaseRepository


class LlmUsageRepository(BaseRepository):
    """Persistence operations for LLM usage quotas and BO-5 cost analytics."""

    async def create(self, log: LlmUsageLog) -> LlmUsageLog:
        self.session.add(log)
        await self.session.flush()
        return log

    async def count_user_calls_since(self, user_id: uuid.UUID, since: datetime) -> int:
        stmt = (
            select(func.count())
            .select_from(LlmUsageLog)
            .where(
                LlmUsageLog.user_id == user_id,
                LlmUsageLog.created_at >= since,
                LlmUsageLog.status.in_([LlmCallStatus.SUCCESS, LlmCallStatus.FALLBACK]),
            )
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def get_admin_summary_since(self, since: datetime) -> dict[str, object]:
        stmt = select(
            func.count(LlmUsageLog.id),
            func.count(func.distinct(LlmUsageLog.user_id)),
            func.coalesce(func.sum(LlmUsageLog.input_tokens), 0),
            func.coalesce(func.sum(LlmUsageLog.output_tokens), 0),
            func.coalesce(func.sum(LlmUsageLog.estimated_cost_usd), Decimal("0")),
            func.avg(LlmUsageLog.latency_ms),
        ).where(LlmUsageLog.created_at >= since)
        row = (await self.session.execute(stmt)).one()
        total_calls = int(row[0] or 0)
        active_users = int(row[1] or 0)
        total_cost = Decimal(row[4] or 0)
        cost_per_user = float(total_cost / active_users) if active_users > 0 else 0.0
        return {
            "total_calls": total_calls,
            "active_users": active_users,
            "total_input_tokens": int(row[2] or 0),
            "total_output_tokens": int(row[3] or 0),
            "total_estimated_cost_usd": float(total_cost),
            "cost_per_active_user_usd": round(cost_per_user, 6),
            "avg_latency_ms": round(float(row[5]), 2) if row[5] is not None else 0.0,
        }

    async def list_logs_filtered(
        self,
        *,
        status: LlmCallStatus | None = None,
        since: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[LlmUsageLog], int]:
        filters = []
        if status is not None:
            filters.append(LlmUsageLog.status == status)
        if since is not None:
            filters.append(LlmUsageLog.created_at >= since)

        total = int(
            (
                await self.session.execute(
                    select(func.count()).select_from(LlmUsageLog).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(LlmUsageLog)
            .where(*filters)
            .order_by(LlmUsageLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total
