from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import get_current_user, get_focus_service, get_task_service, get_uow
from app.db.models.enums import ChangeSource, TaskPriority, TaskStatus
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.common import PaginatedResponse
from app.schemas.task import (
    FocusQueueResponse,
    FocusTaskItemResponse,
    SubtaskCreateRequest,
    SubtaskResponse,
    SubtaskUpdateRequest,
    TaskCompleteResponse,
    TaskCreateRequest,
    TaskResponse,
    TaskUpdateRequest,
)
from app.services.focus_service import FocusService
from app.services.task_service import TaskService

router = APIRouter(prefix="/tasks", tags=["Tasks & Subtasks"])


def _parse_if_match_version(if_match: str | None) -> int | None:
    if not if_match:
        return None
    cleaned = if_match.strip().strip('"').lstrip("vV")
    return int(cleaned) if cleaned.isdigit() else None


@router.get(
    "",
    response_model=PaginatedResponse[TaskResponse],
    summary="List tasks with filtering by profile, active context, status, priority, due range, and search (MF-2, MF-10)",
)
async def list_tasks(
    profile_id: uuid.UUID | None = Query(default=None),
    active_profile_only: bool = Query(default=False),
    task_status: TaskStatus | None = Query(default=None, alias="status"),
    priority: TaskPriority | None = Query(default=None),
    due_from: datetime | None = Query(default=None),
    due_to: datetime | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    task_service: TaskService = Depends(get_task_service),
) -> PaginatedResponse[TaskResponse]:
    items, total = await task_service.list_tasks(
        uow,
        user_id=current_user.id,
        profile_id=profile_id,
        active_profile_only=active_profile_only,
        status=task_status,
        priority=priority,
        due_from=due_from,
        due_to=due_to,
        search=search,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[TaskResponse](
        items=[TaskResponse.model_validate(t) for t in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Manually create a task in the owner's client (MF-2, BR-F-01, BR-COMP-01)",
)
async def create_task(
    body: TaskCreateRequest,
    response: Response,
    source: ChangeSource = Query(default=ChangeSource.WEB),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    task_service: TaskService = Depends(get_task_service),
) -> TaskResponse:
    task = await task_service.create_task_direct(
        uow,
        user=current_user,
        title=body.title,
        description=body.description,
        profile_id=body.profile_id,
        priority=body.priority,
        due_at=body.due_at,
        lead_time_minutes=body.lead_time_minutes,
        recurrence_rule=body.recurrence_rule,
        source=source,
    )
    response.headers["ETag"] = f'"v{task.version}"'
    return TaskResponse.model_validate(task)


@router.get(
    "/focus",
    response_model=FocusQueueResponse,
    summary="Build context-aware prioritized focus queue with multimodal notification routing (BR-F-02, BR-COMP-01, BR-I-03)",
)
async def get_focus_queue(
    limit: int = Query(default=10, ge=1, le=50),
    include_other_profiles: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    focus_service: FocusService = Depends(get_focus_service),
) -> FocusQueueResponse:
    result = await focus_service.build_focus_queue(
        uow,
        user=current_user,
        limit=limit,
        include_other_profiles=include_other_profiles,
    )
    return FocusQueueResponse(
        generated_at=result.generated_at,
        active_profile_id=result.active_profile_id,
        active_profile_name=result.active_profile_name,
        desk_user_present=result.desk_user_present,
        in_quiet_hours=result.in_quiet_hours,
        total_open_tasks=result.total_open_tasks,
        items=[
            FocusTaskItemResponse(
                task=TaskResponse.model_validate(item.task),
                focus_score=item.focus_score,
                delivery_channel=item.delivery_channel,
                is_overdue=item.is_overdue,
                score_reasons=item.score_reasons,
            )
            for item in result.items
        ],
    )


@router.get(
    "/{task_id}",
    response_model=TaskResponse,
    summary="Get a single task with its subtasks and ETag version header",
)
async def get_task(
    task_id: uuid.UUID,
    response: Response,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    task_service: TaskService = Depends(get_task_service),
) -> TaskResponse:
    task = await task_service.get_task(uow, user_id=current_user.id, task_id=task_id)
    response.headers["ETag"] = f'"v{task.version}"'
    return TaskResponse.model_validate(task)


@router.patch(
    "/{task_id}",
    response_model=TaskResponse,
    summary="Update a task with optional optimistic concurrency version check (ETag / expected_version)",
)
async def update_task(
    task_id: uuid.UUID,
    body: TaskUpdateRequest,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    task_service: TaskService = Depends(get_task_service),
) -> TaskResponse:
    updates = body.model_dump(exclude_unset=True)
    expected_version = updates.pop("expected_version", None)
    if expected_version is None:
        expected_version = _parse_if_match_version(if_match)

    task = await task_service.update_task_direct(
        uow,
        user=current_user,
        task_id=task_id,
        updates=updates,
        expected_version=expected_version,
    )
    response.headers["ETag"] = f'"v{task.version}"'
    return TaskResponse.model_validate(task)


@router.post(
    "/{task_id}/complete",
    response_model=TaskCompleteResponse,
    summary="Mark a task completed and schedule next occurrence if recurrence_rule is set (MF-2)",
)
async def complete_task(
    task_id: uuid.UUID,
    response: Response,
    expected_version: int | None = Query(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    task_service: TaskService = Depends(get_task_service),
) -> TaskCompleteResponse:
    task, next_task = await task_service.complete_task_direct(
        uow,
        user=current_user,
        task_id=task_id,
        expected_version=expected_version,
    )
    response.headers["ETag"] = f'"v{task.version}"'
    return TaskCompleteResponse(
        task=TaskResponse.model_validate(task),
        next_recurring_task=TaskResponse.model_validate(next_task) if next_task else None,
    )


@router.delete(
    "/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft-delete a task while preserving proposal audit history (BR-F-03)",
)
async def delete_task(
    task_id: uuid.UUID,
    expected_version: int | None = Query(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    task_service: TaskService = Depends(get_task_service),
) -> Response:
    await task_service.soft_delete_task_direct(
        uow,
        user=current_user,
        task_id=task_id,
        expected_version=expected_version,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{task_id}/subtasks",
    response_model=SubtaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a subtask to a task (MF-2)",
)
async def create_subtask(
    task_id: uuid.UUID,
    body: SubtaskCreateRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    task_service: TaskService = Depends(get_task_service),
) -> SubtaskResponse:
    subtask = await task_service.add_subtask(
        uow, user_id=current_user.id, task_id=task_id, title=body.title, position=body.position
    )
    return SubtaskResponse.model_validate(subtask)


@router.patch(
    "/{task_id}/subtasks/{subtask_id}",
    response_model=SubtaskResponse,
    summary="Update a subtask title, completion state, or order (MF-2)",
)
async def update_subtask(
    task_id: uuid.UUID,
    subtask_id: uuid.UUID,
    body: SubtaskUpdateRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    task_service: TaskService = Depends(get_task_service),
) -> SubtaskResponse:
    subtask = await task_service.update_subtask(
        uow,
        user_id=current_user.id,
        task_id=task_id,
        subtask_id=subtask_id,
        title=body.title,
        is_completed=body.is_completed,
        position=body.position,
    )
    return SubtaskResponse.model_validate(subtask)


@router.delete(
    "/{task_id}/subtasks/{subtask_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a subtask",
)
async def delete_subtask(
    task_id: uuid.UUID,
    subtask_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    task_service: TaskService = Depends(get_task_service),
) -> Response:
    await task_service.delete_subtask(
        uow, user_id=current_user.id, task_id=task_id, subtask_id=subtask_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
