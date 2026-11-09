from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.exceptions import AppError

PROBLEM_JSON_MEDIA_TYPE = "application/problem+json"


def build_problem_body(
    *,
    type_uri: str,
    title: str,
    status: int,
    detail: str,
    instance: str,
    error_code: str,
    request_id: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a standard RFC 9457 Problem Details payload."""
    body: dict[str, Any] = {
        "type": type_uri,
        "title": title,
        "status": status,
        "detail": detail,
        "instance": instance,
        "error_code": error_code,
    }
    if request_id:
        body["request_id"] = request_id
    if errors is not None:
        body["errors"] = errors
    if extra:
        body.update(extra)
    return body


def register_exception_handlers(app: FastAPI) -> None:
    """Register global RFC 9457 exception handlers on the FastAPI instance."""

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        body = build_problem_body(
            type_uri=exc.type_uri,
            title=exc.title,
            status=exc.status_code,
            detail=exc.detail,
            instance=str(request.url.path),
            error_code=exc.error_code,
            request_id=request_id,
            extra=exc.extra,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body,
            media_type=PROBLEM_JSON_MEDIA_TYPE,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        formatted_errors = [
            {
                "field": ".".join(str(part) for part in err.get("loc", [])),
                "message": err.get("msg", "Invalid value"),
                "type": err.get("type", "value_error"),
            }
            for err in exc.errors()
        ]
        body = build_problem_body(
            type_uri="https://contexta.app/problems/request-validation-error",
            title="Request validation error",
            status=422,
            detail="One or more request parameters failed validation.",
            instance=str(request.url.path),
            error_code="VALIDATION_ERROR",
            request_id=request_id,
            errors=formatted_errors,
        )
        return JSONResponse(
            status_code=422,
            content=body,
            media_type=PROBLEM_JSON_MEDIA_TYPE,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        body = build_problem_body(
            type_uri=f"https://contexta.app/problems/http-{exc.status_code}",
            title=f"HTTP {exc.status_code}",
            status=exc.status_code,
            detail=str(exc.detail),
            instance=str(request.url.path),
            error_code=f"HTTP_{exc.status_code}",
            request_id=request_id,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body,
            media_type=PROBLEM_JSON_MEDIA_TYPE,
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        body = build_problem_body(
            type_uri="https://contexta.app/problems/internal-server-error",
            title="Internal server error",
            status=500,
            detail="An unexpected internal server error occurred.",
            instance=str(request.url.path),
            error_code="INTERNAL_SERVER_ERROR",
            request_id=request_id,
        )
        return JSONResponse(
            status_code=500,
            content=body,
            media_type=PROBLEM_JSON_MEDIA_TYPE,
        )
