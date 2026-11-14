from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.adapters.google_oauth import GoogleOAuthVerifier
from app.core.config import Settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    sha256_hex,
    verify_password,
)
from app.db.models.enums import ChangeSource, NotificationPolicy, SubscriptionTier, UserRole
from app.db.models.profile import ContextProfile
from app.db.models.user import RefreshToken, User
from app.db.uow import AsyncUnitOfWork


@dataclass(frozen=True)
class AuthTokensResult:
    access_token: str
    refresh_token: str
    expires_in: int
    user: User


class AuthService:
    """Handles registration, login, Google Sign-In, JWT access/refresh rotation, and logout (MF-1)."""

    def __init__(
        self,
        *,
        settings: Settings,
        google_verifier: GoogleOAuthVerifier,
    ) -> None:
        self._settings = settings
        self._google_verifier = google_verifier

    async def register(
        self,
        uow: AsyncUnitOfWork,
        *,
        email: str,
        password: str,
        full_name: str,
        locale: str = "uk",
        user_timezone: str = "Europe/Kyiv",
        user_agent: str | None = None,
    ) -> AuthTokensResult:
        normalized_email = email.strip().lower()
        if await uow.users.get_by_email(normalized_email) is not None:
            raise ConflictError(
                f"User with email '{normalized_email}' already exists.",
                error_code="EMAIL_ALREADY_REGISTERED",
            )

        now = datetime.now(UTC)
        user = await uow.users.create(
            User(
                email=normalized_email,
                password_hash=hash_password(password),
                full_name=full_name.strip(),
                role=UserRole.USER,
                subscription_tier=SubscriptionTier.FREE,
                locale=locale,
                timezone=user_timezone,
            )
        )
        await self._provision_default_profile(uow, user=user, now=now)
        result = await self._issue_token_pair(uow, user=user, user_agent=user_agent, now=now)
        await uow.commit()
        return result

    async def login(
        self,
        uow: AsyncUnitOfWork,
        *,
        email: str,
        password: str,
        user_agent: str | None = None,
    ) -> AuthTokensResult:
        user = await uow.users.get_by_email(email)
        if user is None or not user.password_hash or not verify_password(password, user.password_hash):
            raise AuthenticationError(
                "Invalid email or password.",
                error_code="INVALID_CREDENTIALS",
            )
        if not user.is_active:
            raise AuthenticationError("User account is deactivated.", error_code="ACCOUNT_INACTIVE")

        now = datetime.now(UTC)
        result = await self._issue_token_pair(uow, user=user, user_agent=user_agent, now=now)
        await uow.commit()
        return result

    async def google_sign_in(
        self,
        uow: AsyncUnitOfWork,
        *,
        id_token: str,
        locale: str = "uk",
        user_timezone: str = "Europe/Kyiv",
        user_agent: str | None = None,
    ) -> AuthTokensResult:
        identity = await self._google_verifier.verify_id_token(id_token)
        now = datetime.now(UTC)

        user = await uow.users.get_by_google_sub(identity.sub)
        if user is None:
            user = await uow.users.get_by_email(identity.email)
            if user is not None:
                user.google_sub = identity.sub
            else:
                user = await uow.users.create(
                    User(
                        email=identity.email,
                        password_hash=None,
                        google_sub=identity.sub,
                        full_name=identity.full_name,
                        role=UserRole.USER,
                        subscription_tier=SubscriptionTier.FREE,
                        locale=locale,
                        timezone=user_timezone,
                    )
                )
                await self._provision_default_profile(uow, user=user, now=now)

        if not user.is_active:
            raise AuthenticationError("User account is deactivated.", error_code="ACCOUNT_INACTIVE")

        result = await self._issue_token_pair(uow, user=user, user_agent=user_agent, now=now)
        await uow.commit()
        return result

    async def refresh(
        self,
        uow: AsyncUnitOfWork,
        *,
        raw_refresh_token: str,
        user_agent: str | None = None,
    ) -> AuthTokensResult:
        now = datetime.now(UTC)
        stored = await uow.users.get_refresh_token_by_hash(sha256_hex(raw_refresh_token))
        if stored is None:
            raise AuthenticationError("Invalid refresh token.", error_code="INVALID_REFRESH_TOKEN")

        if stored.revoked_at is not None:
            # Refresh token reuse detected — revoke entire session family!
            await uow.users.revoke_token_family(stored.family_id, now)
            await uow.commit()
            raise AuthenticationError(
                "Refresh token reuse detected. All sessions in this family were revoked.",
                error_code="REFRESH_TOKEN_REUSE_DETECTED",
            )

        if stored.expires_at <= now:
            await uow.users.revoke_refresh_token(stored.id, now)
            await uow.commit()
            raise AuthenticationError("Refresh token has expired.", error_code="REFRESH_TOKEN_EXPIRED")

        user = await uow.users.get_by_id(stored.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("User account is inactive.", error_code="ACCOUNT_INACTIVE")

        await uow.users.revoke_refresh_token(stored.id, now)
        result = await self._issue_token_pair(
            uow,
            user=user,
            user_agent=user_agent or stored.user_agent,
            family_id=stored.family_id,
            now=now,
        )
        await uow.commit()
        return result

    async def logout(self, uow: AsyncUnitOfWork, *, raw_refresh_token: str) -> None:
        stored = await uow.users.get_refresh_token_by_hash(sha256_hex(raw_refresh_token))
        if stored is not None and stored.revoked_at is None:
            await uow.users.revoke_refresh_token(stored.id, datetime.now(UTC))
            await uow.commit()

    async def logout_all(self, uow: AsyncUnitOfWork, *, user_id: uuid.UUID) -> int:
        revoked = await uow.users.revoke_all_user_tokens(user_id, datetime.now(UTC))
        await uow.commit()
        return revoked

    async def _provision_default_profile(
        self, uow: AsyncUnitOfWork, *, user: User, now: datetime
    ) -> ContextProfile:
        """Guarantee BR-F-02 immediately at registration by creating one active default profile."""
        default_name = "Робота" if user.locale == "uk" else "Work"
        profile = await uow.profiles.create(
            ContextProfile(
                user_id=user.id,
                name=default_name,
                color_hex="#2563EB",
                physical_button_number=1,
                is_active=True,
                notification_policy=NotificationPolicy.NORMAL,
            )
        )
        await uow.profiles.open_initial_interval(
            user_id=user.id,
            profile_id=profile.id,
            activated_at=now,
            source=ChangeSource.WEB,
        )
        return profile

    async def _issue_token_pair(
        self,
        uow: AsyncUnitOfWork,
        *,
        user: User,
        user_agent: str | None,
        now: datetime,
        family_id: uuid.UUID | None = None,
    ) -> AuthTokensResult:
        access_token, expires_in = create_access_token(
            user_id=user.id,
            role=user.role.value,
            settings=self._settings,
        )
        raw_refresh, refresh_hash = generate_refresh_token()
        await uow.users.create_refresh_token(
            RefreshToken(
                user_id=user.id,
                token_hash=refresh_hash,
                family_id=family_id or uuid.uuid4(),
                user_agent=user_agent[:255] if user_agent else None,
                expires_at=now + timedelta(days=self._settings.refresh_token_expire_days),
            )
        )
        return AuthTokensResult(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=expires_in,
            user=user,
        )
