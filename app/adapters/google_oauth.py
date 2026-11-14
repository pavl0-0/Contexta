from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from app.core.exceptions import AuthenticationError


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    full_name: str
    email_verified: bool


class GoogleOAuthVerifier(Protocol):
    """Protocol for verifying Google OAuth2 ID tokens (MF-1)."""

    async def verify_id_token(self, id_token: str) -> GoogleIdentity: ...


class DefaultGoogleOAuthVerifier:
    """Production Google OAuth2 ID token verifier via google-auth."""

    def __init__(self, client_id: str) -> None:
        self._client_id = client_id.strip()

    async def verify_id_token(self, id_token: str) -> GoogleIdentity:
        if not self._client_id:
            raise AuthenticationError(
                "Google Sign-In is not configured on this server (missing GOOGLE_CLIENT_ID).",
                error_code="GOOGLE_OAUTH_NOT_CONFIGURED",
            )
        try:
            claims = await asyncio.to_thread(self._verify_sync, id_token)
        except Exception as exc:
            raise AuthenticationError(
                "Invalid or expired Google ID token.",
                error_code="INVALID_GOOGLE_TOKEN",
            ) from exc

        sub = str(claims.get("sub", ""))
        email = str(claims.get("email", "")).strip().lower()
        if not sub or not email:
            raise AuthenticationError("Google ID token is missing required sub/email claims.")
        return GoogleIdentity(
            sub=sub,
            email=email,
            full_name=str(claims.get("name") or email.split("@")[0]),
            email_verified=bool(claims.get("email_verified", False)),
        )

    def _verify_sync(self, token: str) -> dict[str, object]:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token as google_id_token

        return dict(
            google_id_token.verify_oauth2_token(
                token,
                google_requests.Request(),
                self._client_id,
            )
        )
