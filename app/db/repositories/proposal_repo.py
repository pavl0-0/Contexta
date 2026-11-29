from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, update

from app.db.models.enums import ChangeSource, ProposalStatus
from app.db.models.proposal import ChangeProposal
from app.db.repositories.base import BaseRepository


class ProposalRepository(BaseRepository):
    """Append-preserving repository for Change Proposals (MF-5, BR-F-03, BR-C-03).

    Deliberately exposes NO physical deletion method to enforce BR-F-03.
    """

    async def create(self, proposal: ChangeProposal) -> ChangeProposal:
        self.session.add(proposal)
        await self.session.flush()
        return proposal

    async def get_by_id_for_user(
        self, proposal_id: uuid.UUID, user_id: uuid.UUID
    ) -> ChangeProposal | None:
        stmt = select(ChangeProposal).where(
            ChangeProposal.id == proposal_id, ChangeProposal.user_id == user_id
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_for_update(
        self, proposal_id: uuid.UUID, user_id: uuid.UUID
    ) -> ChangeProposal | None:
        stmt = (
            select(ChangeProposal)
            .where(ChangeProposal.id == proposal_id, ChangeProposal.user_id == user_id)
            .with_for_update()
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def expire_overdue_for_user(self, user_id: uuid.UUID, now: datetime) -> int:
        """Transition pending proposals past 24h TTL to Expired (BR-C-03)."""
        result = await self.session.execute(
            update(ChangeProposal)
            .where(
                ChangeProposal.user_id == user_id,
                ChangeProposal.status == ProposalStatus.PENDING,
                ChangeProposal.expires_at <= now,
            )
            .values(status=ProposalStatus.EXPIRED, updated_at=now)
        )
        await self.session.flush()
        return int(result.rowcount or 0)

    async def list_filtered(
        self,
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
        filters = [ChangeProposal.user_id == user_id]
        if status is not None:
            filters.append(ChangeProposal.status == status)
        if source is not None:
            filters.append(ChangeProposal.source == source)
        if from_dt is not None:
            filters.append(ChangeProposal.created_at >= from_dt)
        if to_dt is not None:
            filters.append(ChangeProposal.created_at <= to_dt)
        if search:
            filters.append(ChangeProposal.original_request_text.ilike(f"%{search.strip()}%"))

        total = int(
            (
                await self.session.execute(
                    select(func.count()).select_from(ChangeProposal).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(ChangeProposal)
            .where(*filters)
            .order_by(ChangeProposal.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def list_in_period(
        self,
        *,
        user_id: uuid.UUID,
        window_start: datetime,
        window_end: datetime,
    ) -> list[ChangeProposal]:
        stmt = select(ChangeProposal).where(
            ChangeProposal.user_id == user_id,
            ChangeProposal.created_at >= window_start,
            ChangeProposal.created_at <= window_end,
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_all_for_export(self, user_id: uuid.UUID) -> list[ChangeProposal]:
        stmt = (
            select(ChangeProposal)
            .where(ChangeProposal.user_id == user_id)
            .order_by(ChangeProposal.created_at.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def count_pending_all(self) -> int:
        stmt = (
            select(func.count())
            .select_from(ChangeProposal)
            .where(ChangeProposal.status == ProposalStatus.PENDING)
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def expire_overdue_all(self, now: datetime) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """Expire all pending proposals past 24h TTL across users and return (proposal_id, user_id)."""
        stmt = (
            update(ChangeProposal)
            .where(
                ChangeProposal.status == ProposalStatus.PENDING,
                ChangeProposal.expires_at <= now,
            )
            .values(status=ProposalStatus.EXPIRED, updated_at=now)
            .returning(ChangeProposal.id, ChangeProposal.user_id)
        )
        rows = (await self.session.execute(stmt)).all()
        await self.session.flush()
        return [(pid, uid) for pid, uid in rows]

    async def scrub_original_text_before(self, user_id: uuid.UUID, cutoff: datetime) -> int:
        """Scrub stored voice/original text older than retention cutoff (CR-6)."""
        result = await self.session.execute(
            update(ChangeProposal)
            .where(
                ChangeProposal.user_id == user_id,
                ChangeProposal.original_request_text.is_not(None),
                ChangeProposal.created_at < cutoff,
            )
            .values(original_request_text=None)
        )
        return int(result.rowcount or 0)

    async def get_activity_counts_since(self, since: datetime) -> dict[str, int]:
        stmt = (
            select(ChangeProposal.status, func.count())
            .where(ChangeProposal.created_at >= since)
            .group_by(ChangeProposal.status)
        )
        rows = (await self.session.execute(stmt)).all()
        return {str(status_val.value): int(cnt) for status_val, cnt in rows}
