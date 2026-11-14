from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.db.models.enums import SubscriptionTier, UserRole
from app.schemas.common import OrmSchema


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=120)
    locale: str = Field(default="uk", pattern="^(uk|en)$")
    timezone: str = Field(default="Europe/Kyiv", max_length=64)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class GoogleSignInRequest(BaseModel):
    id_token: str = Field(min_length=10)
    locale: str = Field(default="uk", pattern="^(uk|en)$")
    timezone: str = Field(default="Europe/Kyiv", max_length=64)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=10)


class LogoutRequest(BaseModel):
    refresh_token: str = Field(min_length=10)


class UserPublic(OrmSchema):
    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    subscription_tier: SubscriptionTier
    locale: str
    timezone: str
    transcript_retention_days: int
    is_active: bool
    created_at: datetime


class AuthTokensResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int
    user: UserPublic


class LogoutAllResponse(BaseModel):
    revoked_sessions: int
