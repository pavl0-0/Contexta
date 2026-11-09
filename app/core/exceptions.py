from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base domain/application exception rendered via RFC 9457 Problem Details."""

    status_code: int = 400
    error_code: str = "APPLICATION_ERROR"
    title: str = "Application error"
    type_uri: str = "https://contexta.app/problems/application-error"

    def __init__(
        self,
        detail: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        title: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code
        if title is not None:
            self.title = title
        self.extra = extra or {}


class AuthenticationError(AppError):
    status_code = 401
    error_code = "AUTHENTICATION_FAILED"
    title = "Authentication failed"
    type_uri = "https://contexta.app/problems/authentication-failed"


class ForbiddenError(AppError):
    status_code = 403
    error_code = "FORBIDDEN"
    title = "Forbidden"
    type_uri = "https://contexta.app/problems/forbidden"


class ForbiddenScopeError(ForbiddenError):
    status_code = 403
    error_code = "INSUFFICIENT_TOKEN_SCOPE"
    title = "Insufficient token scope"
    type_uri = "https://contexta.app/problems/insufficient-token-scope"


class NotFoundError(AppError):
    status_code = 404
    error_code = "RESOURCE_NOT_FOUND"
    title = "Resource not found"
    type_uri = "https://contexta.app/problems/not-found"


class ConflictError(AppError):
    status_code = 409
    error_code = "RESOURCE_CONFLICT"
    title = "Conflict"
    type_uri = "https://contexta.app/problems/conflict"


class VersionConflictError(ConflictError):
    status_code = 409
    error_code = "OPTIMISTIC_LOCK_CONFLICT"
    title = "Task version conflict"
    type_uri = "https://contexta.app/problems/version-conflict"


class ProposalExpiredError(AppError):
    status_code = 410
    error_code = "PROPOSAL_EXPIRED"
    title = "Change proposal expired"
    type_uri = "https://contexta.app/problems/proposal-expired"


class UncertainFieldsError(AppError):
    status_code = 422
    error_code = "UNCERTAIN_FIELDS_UNCONFIRMED"
    title = "Uncertain fields require confirmation"
    type_uri = "https://contexta.app/problems/uncertain-fields"


class DomainValidationError(AppError):
    status_code = 422
    error_code = "DOMAIN_VALIDATION_ERROR"
    title = "Validation error"
    type_uri = "https://contexta.app/problems/validation-error"


class QuotaExceededError(AppError):
    status_code = 429
    error_code = "QUOTA_EXCEEDED"
    title = "Subscription quota exceeded"
    type_uri = "https://contexta.app/problems/quota-exceeded"
