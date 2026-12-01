from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.models.enums import TaskPriority, TaskStatus
from app.schemas.common import OrmSchema


class SubtaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    position: int | None = Field(default=None, ge=0)


class SubtaskUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    is_completed: bool | None = None
    position: int | None = Field(default=None, ge=0)


class SubtaskResponse(OrmSchema):
    id: uuid.UUID
    task_id: uuid.UUID
    title: str
    is_completed: bool
    position: int
    created_at: datetime
    updated_at: datetime


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    profile_id: uuid.UUID | None = Field(
        default=None, description="Defaults to currently active context profile (BR-F-01)."
    )
    priority: TaskPriority = Field(default=TaskPriority.MEDIUM)
    due_at: datetime | None = None
    lead_time_minutes: int = Field(default=30, ge=0, le=43200)
    recurrence_rule: str | None = Field(default=None, max_length=255)


class TaskUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    profile_id: uuid.UUID | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    due_at: datetime | None = None
    lead_time_minutes: int | None = Field(default=None, ge=0, le=43200)
    recurrence_rule: str | None = Field(default=None, max_length=255)
    expected_version: int | None = Field(
        default=None, ge=1, description="Optimistic concurrency version check (BR-A-01)."
    )


class TaskResponse(OrmSchema):
    id: uuid.UUID
    user_id: uuid.UUID
    profile_id: uuid.UUID
    title: str
    description: str | None
    status: TaskStatus
    priority: TaskPriority
    due_at: datetime | None
    lead_time_minutes: int
    reminder_at: datetime | None
    recurrence_rule: str | None
    completed_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    subtasks: list[SubtaskResponse] = Field(default_factory=list)


class TaskCompleteResponse(BaseModel):
    task: TaskResponse
    next_recurring_task: TaskResponse | None = None


class FocusTaskItemResponse(BaseModel):
    task: TaskResponse
    focus_score: float
    delivery_channel: str
    is_overdue: bool
    score_reasons: list[str]


class FocusQueueResponse(BaseModel):
    generated_at: datetime
    active_profile_id: uuid.UUID | None
    active_profile_name: str | None
    desk_user_present: bool
    in_quiet_hours: bool
    total_open_tasks: int
    items: list[FocusTaskItemResponse]
