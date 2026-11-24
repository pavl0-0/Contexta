from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import ContextActor, get_context_actor, get_current_user, get_event_service, get_uow
from app.db.models.enums import EventCategory
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.common import PaginatedResponse
from app.schemas.event import (
    ContextEventBatchIn,
    ContextEventBatchResponse,
    ContextEventIn,
    ContextEventIngestionResponse,
    DomainEventResponse,
)
from app.services.event_service import EventService

router = APIRouter(prefix="/events", tags=["Events & IoT Context Stream"])


@router.post(
    "/context",
    response_model=ContextEventIngestionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest a single context event from ESP32 Wi-Fi or Android BLE idempotently by UUID (MF-6, BR-F-04, BR-A-02, BR-I-03)",
)
async def ingest_context_event(
    body: ContextEventIn,
    response: Response,
    actor: ContextActor = Depends(get_context_actor),
    uow: AsyncUnitOfWork = Depends(get_uow),
    event_service: EventService = Depends(get_event_service),
) -> ContextEventIngestionResponse:
    result = await event_service.ingest_context_event(
        uow,
        event_id=body.event_id,
        user_id=actor.user_id,
        event_type=body.event_type,
        source=body.source if actor.device is None else actor.default_source,
        occurred_at=body.occurred_at,
        payload=body.payload,
        device=actor.device,
        sequence_number=body.sequence_number,
    )
    if result.deduplicated:
        response.status_code = status.HTTP_200_OK
    return ContextEventIngestionResponse(
        event=DomainEventResponse.model_validate(result.event),
        deduplicated=result.deduplicated,
        active_profile_id=result.active_profile_id,
        presence_inferred=result.presence_inferred,
    )


@router.post(
    "/context/batch",
    response_model=ContextEventBatchResponse,
    summary="Ingest up to 200 buffered context events from ESP32 flash memory in sequence order (MF-20, BR-A-03, BR-F-04)",
)
async def ingest_context_batch(
    body: ContextEventBatchIn,
    actor: ContextActor = Depends(get_context_actor),
    uow: AsyncUnitOfWork = Depends(get_uow),
    event_service: EventService = Depends(get_event_service),
) -> ContextEventBatchResponse:
    events_payload = [
        {
            "event_id": item.event_id,
            "event_type": item.event_type,
            "source": item.source if actor.device is None else actor.default_source,
            "occurred_at": item.occurred_at,
            "sequence_number": item.sequence_number,
            "payload": item.payload,
        }
        for item in body.events
    ]
    results = await event_service.ingest_context_batch(
        uow,
        user_id=actor.user_id,
        events_input=events_payload,
        device=actor.device,
    )
    mapped = [
        ContextEventIngestionResponse(
            event=DomainEventResponse.model_validate(r.event),
            deduplicated=r.deduplicated,
            active_profile_id=r.active_profile_id,
            presence_inferred=r.presence_inferred,
        )
        for r in results
    ]
    dedup_cnt = sum(1 for r in mapped if r.deduplicated)
    return ContextEventBatchResponse(
        total_received=len(mapped),
        newly_stored=len(mapped) - dedup_cnt,
        deduplicated=dedup_cnt,
        results=mapped,
    )


@router.get(
    "",
    response_model=PaginatedResponse[DomainEventResponse],
    summary="List user, context, and command events with filtering (MF-6)",
)
async def list_events(
    category: EventCategory | None = Query(default=None),
    event_type: str | None = Query(default=None),
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    event_service: EventService = Depends(get_event_service),
) -> PaginatedResponse[DomainEventResponse]:
    items, total = await event_service.list_events(
        uow,
        user_id=current_user.id,
        category=category,
        event_type=event_type,
        from_dt=from_date,
        to_dt=to_date,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[DomainEventResponse](
        items=[DomainEventResponse.model_validate(e) for e in items],
        total=total,
        limit=limit,
        offset=offset,
    )
