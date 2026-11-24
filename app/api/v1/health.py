from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends

from app.api.deps import get_app_settings, get_uow
from app.core.config import Settings
from app.db.uow import AsyncUnitOfWork

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("", summary="Liveness probe")
async def health_check(settings: Settings = Depends(get_app_settings)) -> dict[str, object]:
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
        "timestamp": datetime.now(UTC).isoformat(),
    }


@router.get("/db", summary="Readiness probe with PostgreSQL connectivity check")
async def db_health_check(uow: AsyncUnitOfWork = Depends(get_uow)) -> dict[str, object]:
    connected = await uow.ping()
    return {
        "status": "ok" if connected else "degraded",
        "database": "postgresql",
        "connected": connected,
        "timestamp": datetime.now(UTC).isoformat(),
    }
