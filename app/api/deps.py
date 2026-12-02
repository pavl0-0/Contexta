from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, ForbiddenError, ForbiddenScopeError
from app.core.security import decode_access_token, is_device_token, sha256_hex
from app.db.models.device import DeskDevice
from app.db.models.enums import ChangeSource, DeviceStatus, UserRole
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.services.admin_service import AdminService
from app.services.analytics_service import AnalyticsService
from app.services.auth_service import AuthService
from app.services.device_service import DeviceService
from app.services.event_service import EventService
from app.services.focus_service import FocusService
from app.services.intent_service import IntentService
from app.services.maintenance_service import MaintenanceService
from app.services.profile_service import ProfileService
from app.services.proposal_service import ProposalService
from app.services.sync_service import SyncService
from app.services.system_settings_service import SystemSettingsService
from app.services.task_service import TaskService
from app.services.user_service import UserService

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="JWT Access Token (users/admins) or Device Token `ctx_dev_...` (`context:write` only).",
)


@dataclass(frozen=True)
class ContextActor:
    """Actor authorized to emit context events: either an ESP32 desk device or a user's mobile/web client."""

    user_id: uuid.UUID
    device: DeskDevice | None
    default_source: ChangeSource


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


async def get_uow(request: Request) -> AsyncIterator[AsyncUnitOfWork]:
    uow = AsyncUnitOfWork(request.app.state.session_factory)
    async with uow:
        yield uow


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.auth_service


def get_user_service(request: Request) -> UserService:
    return request.app.state.user_service


def get_device_service(request: Request) -> DeviceService:
    return request.app.state.device_service


def get_profile_service(request: Request) -> ProfileService:
    return request.app.state.profile_service


def get_task_service(request: Request) -> TaskService:
    return request.app.state.task_service


def get_intent_service(request: Request) -> IntentService:
    return request.app.state.intent_service


def get_proposal_service(request: Request) -> ProposalService:
    return request.app.state.proposal_service


def get_sync_service(request: Request) -> SyncService:
    return request.app.state.sync_service


def get_event_service(request: Request) -> EventService:
    return request.app.state.event_service


def get_analytics_service(request: Request) -> AnalyticsService:
    return request.app.state.analytics_service


def get_admin_service(request: Request) -> AdminService:
    return request.app.state.admin_service


def get_system_settings_service(request: Request) -> SystemSettingsService:
    return request.app.state.system_settings_service


def get_focus_service(request: Request) -> FocusService:
    return request.app.state.focus_service


def get_maintenance_service(request: Request) -> MaintenanceService:
    return request.app.state.maintenance_service


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    settings: Settings = Depends(get_app_settings),
    uow: AsyncUnitOfWork = Depends(get_uow),
) -> User:
    """Authenticate an end-user or admin JWT; strictly reject ESP32 device tokens with 403 (BR-C-02)."""
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("Authorization Bearer token is required.", error_code="MISSING_TOKEN")

    token = credentials.credentials
    if is_device_token(token):
        # BR-C-02: Desk device token has scope "context:write" only -> MUST return 403 Forbidden!
        device = await uow.devices.get_by_token_hash(sha256_hex(token))
        if device is None:
            raise AuthenticationError("Invalid device token.", error_code="INVALID_DEVICE_TOKEN")
        raise ForbiddenScopeError(
            "Desk device tokens are restricted to scope 'context:write' and cannot access user or task endpoints (BR-C-02).",
            extra={"required_scope": "user", "token_scope": device.token_scope},
        )

    try:
        payload = decode_access_token(token, settings)
        user_id = uuid.UUID(str(payload["sub"]))
    except (jwt.PyJWTError, ValueError) as exc:
        raise AuthenticationError(
            "Invalid or expired access token.", error_code="INVALID_ACCESS_TOKEN"
        ) from exc

    user = await uow.users.get_by_id(user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("User not found or inactive.", error_code="USER_INACTIVE")
    return user


async def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Require administrator role (Section 3.1 Administration)."""
    if current_user.role != UserRole.ADMIN:
        raise ForbiddenError(
            "Administrator privileges are required for this endpoint.",
            error_code="ADMIN_REQUIRED",
        )
    return current_user


async def get_context_actor(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    settings: Settings = Depends(get_app_settings),
    uow: AsyncUnitOfWork = Depends(get_uow),
) -> ContextActor:
    """Allow either a paired active ESP32 device token (context:write) or an authenticated user JWT."""
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("Authorization Bearer token is required.", error_code="MISSING_TOKEN")

    token = credentials.credentials
    if is_device_token(token):
        device = await uow.devices.get_by_token_hash(sha256_hex(token))
        if device is None:
            raise AuthenticationError("Invalid device token.", error_code="INVALID_DEVICE_TOKEN")
        if device.status != DeviceStatus.ACTIVE:
            raise ForbiddenError(
                f"Desk device is {device.status.value} and cannot publish context events.",
                error_code="DEVICE_BLOCKED_OR_REVOKED",
            )
        return ContextActor(
            user_id=device.user_id,
            device=device,
            default_source=ChangeSource.DEVICE,
        )

    try:
        payload = decode_access_token(token, settings)
        user_id = uuid.UUID(str(payload["sub"]))
    except (jwt.PyJWTError, ValueError) as exc:
        raise AuthenticationError(
            "Invalid or expired access token.", error_code="INVALID_ACCESS_TOKEN"
        ) from exc

    user = await uow.users.get_by_id(user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("User not found or inactive.", error_code="USER_INACTIVE")
    return ContextActor(
        user_id=user.id,
        device=None,
        default_source=ChangeSource.MOBILE,
    )
