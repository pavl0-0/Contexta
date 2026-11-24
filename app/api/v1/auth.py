from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.deps import get_auth_service, get_current_user, get_uow
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.auth import (
    AuthTokensResponse,
    GoogleSignInRequest,
    LoginRequest,
    LogoutAllResponse,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    UserPublic,
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=AuthTokensResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account with email and password (MF-1)",
)
async def register(
    body: RegisterRequest,
    user_agent: str | None = Header(default=None),
    uow: AsyncUnitOfWork = Depends(get_uow),
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthTokensResponse:
    result = await auth_service.register(
        uow,
        email=str(body.email),
        password=body.password,
        full_name=body.full_name,
        locale=body.locale,
        user_timezone=body.timezone,
        user_agent=user_agent,
    )
    return AuthTokensResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        expires_in=result.expires_in,
        user=UserPublic.model_validate(result.user),
    )


@router.post(
    "/login",
    response_model=AuthTokensResponse,
    summary="Authenticate with email and password (MF-1)",
)
async def login(
    body: LoginRequest,
    user_agent: str | None = Header(default=None),
    uow: AsyncUnitOfWork = Depends(get_uow),
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthTokensResponse:
    result = await auth_service.login(
        uow,
        email=str(body.email),
        password=body.password,
        user_agent=user_agent,
    )
    return AuthTokensResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        expires_in=result.expires_in,
        user=UserPublic.model_validate(result.user),
    )


@router.post(
    "/google",
    response_model=AuthTokensResponse,
    summary="Sign in or register via Google OAuth2 ID token (MF-1)",
)
async def google_sign_in(
    body: GoogleSignInRequest,
    user_agent: str | None = Header(default=None),
    uow: AsyncUnitOfWork = Depends(get_uow),
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthTokensResponse:
    result = await auth_service.google_sign_in(
        uow,
        id_token=body.id_token,
        locale=body.locale,
        user_timezone=body.timezone,
        user_agent=user_agent,
    )
    return AuthTokensResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        expires_in=result.expires_in,
        user=UserPublic.model_validate(result.user),
    )


@router.post(
    "/refresh",
    response_model=AuthTokensResponse,
    summary="Rotate refresh token and issue a new JWT access token (MF-1)",
)
async def refresh_tokens(
    body: RefreshRequest,
    user_agent: str | None = Header(default=None),
    uow: AsyncUnitOfWork = Depends(get_uow),
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthTokensResponse:
    result = await auth_service.refresh(
        uow,
        raw_refresh_token=body.refresh_token,
        user_agent=user_agent,
    )
    return AuthTokensResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        expires_in=result.expires_in,
        user=UserPublic.model_validate(result.user),
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a single refresh token session",
)
async def logout(
    body: LogoutRequest,
    uow: AsyncUnitOfWork = Depends(get_uow),
    auth_service: AuthService = Depends(get_auth_service),
) -> Response:
    await auth_service.logout(uow, raw_refresh_token=body.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/logout-all",
    response_model=LogoutAllResponse,
    summary="Logout from all devices by revoking all refresh tokens (MF-1)",
)
async def logout_all(
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    auth_service: AuthService = Depends(get_auth_service),
) -> LogoutAllResponse:
    revoked = await auth_service.logout_all(uow, user_id=current_user.id)
    return LogoutAllResponse(revoked_sessions=revoked)
