from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import selectinload

from app.db.models.enums import TaskPriority, TaskStatus
from app.db.models.task import Subtask, Task
from app.db.repositories.base import BaseRepository


class TaskRepository(BaseRepository):
    """Persistence operations for tasks and subtasks with soft delete and optimistic locking."""

    async def get_by_id_for_user(
        self, task_id: uuid.UUID, user_id: uuid.UUID, *, include_deleted: bool = False
    ) -> Task | None:
        stmt = (
            select(Task)
            .options(selectinload(Task.subtasks))
            .where(Task.id == task_id, Task.user_id == user_id)
        )
        if not include_deleted:
            stmt = stmt.where(Task.deleted_at.is_(None))
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_for_update(
        self, task_id: uuid.UUID, user_id: uuid.UUID, *, include_deleted: bool = False
    ) -> Task | None:
        stmt = (
            select(Task)
            .options(selectinload(Task.subtasks))
            .where(Task.id == task_id, Task.user_id == user_id)
            .with_for_update()
        )
        if not include_deleted:
            stmt = stmt.where(Task.deleted_at.is_(None))
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_filtered(
        self,
        *,
        user_id: uuid.UUID,
        profile_id: uuid.UUID | None = None,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        due_from: datetime | None = None,
        due_to: datetime | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        filters = [Task.user_id == user_id, Task.deleted_at.is_(None)]
        if profile_id is not None:
            filters.append(Task.profile_id == profile_id)
        if status is not None:
            filters.append(Task.status == status)
        if priority is not None:
            filters.append(Task.priority == priority)
        if due_from is not None:
            filters.append(Task.due_at >= due_from)
        if due_to is not None:
            filters.append(Task.due_at <= due_to)
        if search:
            pattern = f"%{search.strip()}%"
            filters.append(Task.title.ilike(pattern))

        count_stmt = select(func.count()).select_from(Task).where(*filters)
        total = int((await self.session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Task)
            .options(selectinload(Task.subtasks))
            .where(*filters)
            .order_by(Task.due_at.asc().nulls_last(), Task.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def count_active_for_profile(self, profile_id: uuid.UUID, user_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(Task)
            .where(
                Task.profile_id == profile_id,
                Task.user_id == user_id,
                Task.deleted_at.is_(None),
            )
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def count_all_for_profile(self, profile_id: uuid.UUID, user_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(Task)
            .where(Task.profile_id == profile_id, Task.user_id == user_id)
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def create(self, task: Task) -> Task:
        self.session.add(task)
        await self.session.flush()
        await self.session.refresh(task, attribute_names=["subtasks"])
        return task

    async def find_by_title_fragment(self, user_id: uuid.UUID, hint: str) -> Task | None:
        stmt = (
            select(Task)
            .where(
                Task.user_id == user_id,
                Task.deleted_at.is_(None),
                Task.title.ilike(f"%{hint.strip()}%"),
            )
            .order_by(Task.updated_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_for_period_analytics(
        self,
        *,
        user_id: uuid.UUID,
        window_start: datetime,
        window_end: datetime,
    ) -> list[Task]:
        stmt = select(Task).where(
            Task.user_id == user_id,
            Task.deleted_at.is_(None),
            (
                (Task.created_at.between(window_start, window_end))
                | (Task.completed_at.between(window_start, window_end))
                | (Task.due_at.between(window_start, window_end))
            ),
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_open_for_focus(
        self, user_id: uuid.UUID, *, profile_id: uuid.UUID | None = None
    ) -> list[Task]:
        """Return all non-deleted open (todo/in_progress) tasks with subtasks for focus scoring."""
        filters = [
            Task.user_id == user_id,
            Task.deleted_at.is_(None),
            Task.status.in_([TaskStatus.TODO, TaskStatus.IN_PROGRESS]),
        ]
        if profile_id is not None:
            filters.append(Task.profile_id == profile_id)
        stmt = (
            select(Task)
            .options(selectinload(Task.subtasks))
            .where(*filters)
            .order_by(Task.due_at.asc().nulls_last(), Task.created_at.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_all_for_export(self, user_id: uuid.UUID) -> list[Task]:
        stmt = (
            select(Task)
            .options(selectinload(Task.subtasks))
            .where(Task.user_id == user_id)
            .order_by(Task.created_at.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    # --- Subtasks ---
    async def create_subtask(self, subtask: Subtask) -> Subtask:
        self.session.add(subtask)
        await self.session.flush()
        return subtask

    async def get_subtask_for_user(
        self, subtask_id: uuid.UUID, task_id: uuid.UUID, user_id: uuid.UUID
    ) -> Subtask | None:
        stmt = (
            select(Subtask)
            .join(Task, Subtask.task_id == Task.id)
            .where(
                Subtask.id == subtask_id,
                Subtask.task_id == task_id,
                Task.user_id == user_id,
                Task.deleted_at.is_(None),
            )
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def delete_subtask(self, subtask_id: uuid.UUID) -> bool:
        result = await self.session.execute(delete(Subtask).where(Subtask.id == subtask_id))
        await self.session.flush()
        return (result.rowcount or 0) > 0
