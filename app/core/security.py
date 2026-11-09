from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

DEVICE_TOKEN_PREFIX = "ctx_dev_"

_password_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=2,
)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def sha256_hex(raw_value: str) -> str:
    """Compute SHA-256 hex digest for storing opaque tokens and pairing codes."""
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()


def generate_refresh_token() -> tuple[str, str]:
    """Return (raw_token, sha256_hash) for an opaque refresh token."""
    raw = f"ctx_ref_{secrets.token_urlsafe(48)}"
    return raw, sha256_hex(raw)


def generate_device_token() -> tuple[str, str]:
    """Return (raw_token, sha256_hash) for a revocable ESP32 desk device token."""
    raw = f"{DEVICE_TOKEN_PREFIX}{secrets.token_urlsafe(36)}"
    return raw, sha256_hex(raw)


def generate_pairing_code() -> tuple[str, str]:
    """Return a cryptographically secure 6-digit pairing code and its SHA-256 hash."""
    code = f"{secrets.randbelow(1_000_000):06d}"
    return code, sha256_hex(code)


def is_device_token(token: str) -> bool:
    """Check whether a Bearer token uses the desk device token prefix."""
    return token.startswith(DEVICE_TOKEN_PREFIX)


def create_access_token(
    *,
    user_id: uuid.UUID,
    role: str,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Create a signed JWT access token (default TTL 15 min per MF-1)."""
    now = datetime.now(UTC)
    delta = expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    exp = now + delta
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "type": "access",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, int(delta.total_seconds())


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Decode and validate a signed JWT access token."""
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
        options={"require": ["sub", "exp", "iat", "type", "role"]},
    )
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Token type must be 'access'")
    return payload
