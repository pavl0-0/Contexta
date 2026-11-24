from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    admin,
    analytics,
    auth,
    devices,
    events,
    health,
    intents,
    profiles,
    proposals,
    sync,
    tasks,
    users,
)

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health.router)
api_v1_router.include_router(auth.router)
api_v1_router.include_router(users.router)
api_v1_router.include_router(devices.router)
api_v1_router.include_router(profiles.router)
api_v1_router.include_router(tasks.router)
api_v1_router.include_router(intents.router)
api_v1_router.include_router(proposals.router)
api_v1_router.include_router(sync.router)
api_v1_router.include_router(events.router)
api_v1_router.include_router(analytics.router)
api_v1_router.include_router(admin.router)
