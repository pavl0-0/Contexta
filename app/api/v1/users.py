from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_current_user, get_uow, get_user_service
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.auth import UserPublic
from app.schemas.user import GdprExportResponse, UserMeResponse, UserUpdateRequest
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["Users & Privacy"])


@router.get(
    "/me",
    response_model=UserMeResponse,
    summary="Get authenticated user profile, active context profile, and LLM quota",
)
async def get_me(
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    user_service: UserService = Depends(get_user_service),
) -> UserMeResponse:
    summary = await user_service.get_profile_summary(uow, user_id=current_user.id)
    return UserMeResponse(
        user=UserPublic.model_validate(summary["user"]),
        active_profile_id=summary["active_profile_id"],
        llm_used_this_month=summary["llm_used_this_month"],
        llm_monthly_limit=summary["llm_monthly_limit"],
    )


@router.patch(
    "/me",
    response_model=UserPublic,
    summary="Update user profile, locale, timezone, or voice transcript retention (CR-6)",
)
async def update_me(
    body: UserUpdateRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    user_service: UserService = Depends(get_user_service),
) -> UserPublic:
    user = await user_service.update_me(
        uow,
        user_id=current_user.id,
        full_name=body.full_name,
        locale=body.locale,
        user_timezone=body.timezone,
        transcript_retention_days=body.transcript_retention_days,
    )
    return UserPublic.model_validate(user)


@router.get(
    "/me/export",
    response_model=GdprExportResponse,
    summary="Export all personal user data as structured JSON (CR-6 / GDPR)",
)
async def export_my_data(
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    user_service: UserService = Depends(get_user_service),
) -> GdprExportResponse:
    exported = await user_service.export_user_data(uow, user_id=current_user.id)
    return GdprExportResponse(**exported)


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Permanently delete user account and all associated personal data (CR-6 / GDPR)",
)
async def delete_my_account(
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    user_service: UserService = Depends(get_user_service),
) -> Response:
    await user_service.delete_account(uow, user_id=current_user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
