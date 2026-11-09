from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class OrmSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PaginatedResponse[T](BaseModel):
    items: list[T]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class ProblemDetailsResponse(BaseModel):
    """RFC 9457 Problem Details schema documented in OpenAPI 3.1."""

    type: str
    title: str
    status: int
    detail: str
    instance: str
    error_code: str
    request_id: str | None = None
    errors: list[dict[str, Any]] | None = None
