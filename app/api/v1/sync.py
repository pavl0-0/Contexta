from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user, get_sync_service, get_uow
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.sync import SyncOperationResultItem, SyncOutboxRequest, SyncOutboxResponse
from app.services.sync_service import SyncOperationInput, SyncService

router = APIRouter(prefix="/sync", tags=["Offline Synchronization"])


@router.post(
    "/outbox",
    response_model=SyncOutboxResponse,
    summary="Synchronize offline operations chronologically with conflict proposal generation (MF-17, BR-A-03, BR-I-02)",
)
async def sync_outbox(
    body: SyncOutboxRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    sync_service: SyncService = Depends(get_sync_service),
) -> SyncOutboxResponse:
    inputs = [
        SyncOperationInput(
            operation_id=op.operation_id,
            intent_type=op.intent_type,
            task_id=op.task_id,
            base_version=op.base_version,
            payload=op.payload,
            client_timestamp=op.client_timestamp,
            client_sequence=op.client_sequence,
        )
        for op in body.operations
    ]
    outcomes = await sync_service.process_outbox(uow, user=current_user, operations=inputs)
    items = [
        SyncOperationResultItem(
            operation_id=o.operation_id,
            status=o.status,
            task_id=o.task_id,
            new_version=o.new_version,
            proposal_id=o.proposal_id,
            detail=o.detail,
        )
        for o in outcomes
    ]
    applied_cnt = sum(1 for i in items if i.status == "applied")
    conflict_cnt = sum(1 for i in items if i.status == "conflict_proposal_created")
    return SyncOutboxResponse(
        processed=len(items),
        applied=applied_cnt,
        conflicts=conflict_cnt,
        results=items,
    )
