from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import get_current_user, get_profile_service, get_uow
from app.db.models.enums import ChangeSource
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.profile import (
    ContextProfileResponse,
    CreateProfileRequest,
    UpdateProfileRequest,
)
from app.services.profile_service import ProfileService

router = APIRouter(prefix="/profiles", tags=["Context Profiles"])


@router.get(
    "",
    response_model=list[ContextProfileResponse],
    summary="List all context profiles for the current user (MF-4)",
)
async def list_profiles(
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    profile_service: ProfileService = Depends(get_profile_service),
) -> list[ContextProfileResponse]:
    profiles = await profile_service.list_profiles(uow, user_id=current_user.id)
    return [ContextProfileResponse.model_validate(p) for p in profiles]


@router.post(
    "",
    response_model=ContextProfileResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new context profile (Free tier max 2, Pro unlimited)",
)
async def create_profile(
    body: CreateProfileRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    profile_service: ProfileService = Depends(get_profile_service),
) -> ContextProfileResponse:
    profile = await profile_service.create_profile(
        uow,
        user=current_user,
        name=body.name,
        color_hex=body.color_hex,
        physical_button_number=body.physical_button_number,
        notification_policy=body.notification_policy,
        quiet_hours_start=body.quiet_hours_start,
        quiet_hours_end=body.quiet_hours_end,
        working_hours_start=body.working_hours_start,
        working_hours_end=body.working_hours_end,
        filter_rules=body.filter_rules,
        ambient_behavior=body.ambient_behavior,
    )
    return ContextProfileResponse.model_validate(profile)


@router.get(
    "/{profile_id}",
    response_model=ContextProfileResponse,
    summary="Get a specific context profile",
)
async def get_profile(
    profile_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    profile_service: ProfileService = Depends(get_profile_service),
) -> ContextProfileResponse:
    profile = await profile_service.get_profile(uow, user_id=current_user.id, profile_id=profile_id)
    return ContextProfileResponse.model_validate(profile)


@router.patch(
    "/{profile_id}",
    response_model=ContextProfileResponse,
    summary="Update context profile settings, button mapping, quiet hours, or filter rules (MF-4, MF-11)",
)
async def update_profile(
    profile_id: uuid.UUID,
    body: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    profile_service: ProfileService = Depends(get_profile_service),
) -> ContextProfileResponse:
    updates = body.model_dump(exclude_unset=True)
    profile = await profile_service.update_profile(
        uow, user_id=current_user.id, profile_id=profile_id, updates=updates
    )
    return ContextProfileResponse.model_validate(profile)


@router.post(
    "/{profile_id}/activate",
    response_model=ContextProfileResponse,
    summary="Atomically activate a context profile and deactivate the previous one (BR-F-02, BR-A-02)",
)
async def activate_profile(
    profile_id: uuid.UUID,
    source: ChangeSource = Query(default=ChangeSource.WEB),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    profile_service: ProfileService = Depends(get_profile_service),
) -> ContextProfileResponse:
    profile = await profile_service.activate_profile(
        uow, user_id=current_user.id, profile_id=profile_id, source=source
    )
    return ContextProfileResponse.model_validate(profile)


@router.delete(
    "/{profile_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a non-active context profile with no assigned tasks (BR-F-01, BR-F-02)",
)
async def delete_profile(
    profile_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    profile_service: ProfileService = Depends(get_profile_service),
) -> Response:
    await profile_service.delete_profile(uow, user_id=current_user.id, profile_id=profile_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
