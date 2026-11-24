from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_user, get_proposal_service, get_uow
from app.db.models.enums import ChangeSource, ProposalStatus
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.common import PaginatedResponse
from app.schemas.proposal import (
    ApproveProposalRequest,
    ApproveProposalResponse,
    ChangeProposalResponse,
    RejectProposalRequest,
)
from app.schemas.task import TaskResponse
from app.services.proposal_service import ProposalService

router = APIRouter(prefix="/proposals", tags=["Change Proposals (Approval Workflow)"])


@router.get(
    "",
    response_model=PaginatedResponse[ChangeProposalResponse],
    summary="List approval history and pending change proposals with filters (MF-5, MF-12, BR-C-03)",
)
async def list_proposals(
    proposal_status: ProposalStatus | None = Query(default=None, alias="status"),
    source: ChangeSource | None = Query(default=None),
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    proposal_service: ProposalService = Depends(get_proposal_service),
) -> PaginatedResponse[ChangeProposalResponse]:
    items, total = await proposal_service.list_proposals(
        uow,
        user_id=current_user.id,
        status=proposal_status,
        source=source,
        from_dt=from_date,
        to_dt=to_date,
        search=search,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[ChangeProposalResponse](
        items=[ChangeProposalResponse.model_validate(p) for p in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{proposal_id}",
    response_model=ChangeProposalResponse,
    summary="Retrieve full details, diff, and field confidences of a change proposal",
)
async def get_proposal(
    proposal_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    proposal_service: ProposalService = Depends(get_proposal_service),
) -> ChangeProposalResponse:
    proposal = await proposal_service.get_proposal(
        uow, user_id=current_user.id, proposal_id=proposal_id
    )
    return ChangeProposalResponse.model_validate(proposal)


@router.post(
    "/{proposal_id}/approve",
    response_model=ApproveProposalResponse,
    summary="Explicitly approve and apply a pending change proposal (MF-5, BR-C-01, BR-A-01, BR-I-01)",
)
async def approve_proposal(
    proposal_id: uuid.UUID,
    body: ApproveProposalRequest | None = None,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    proposal_service: ProposalService = Depends(get_proposal_service),
) -> ApproveProposalResponse:
    req = body or ApproveProposalRequest()
    result = await proposal_service.approve_proposal(
        uow,
        user=current_user,
        proposal_id=proposal_id,
        overrides=req.overrides,
        confirmed_uncertain_fields=req.confirmed_uncertain_fields,
        decision_reason=req.decision_reason,
    )
    return ApproveProposalResponse(
        proposal=ChangeProposalResponse.model_validate(result.proposal),
        task=TaskResponse.model_validate(result.task) if result.task else None,
        next_recurring_task=(
            TaskResponse.model_validate(result.next_recurring_task)
            if result.next_recurring_task
            else None
        ),
    )


@router.post(
    "/{proposal_id}/reject",
    response_model=ChangeProposalResponse,
    summary="Reject a pending change proposal while retaining it permanently in history (MF-5, BR-F-03)",
)
async def reject_proposal(
    proposal_id: uuid.UUID,
    body: RejectProposalRequest | None = None,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    proposal_service: ProposalService = Depends(get_proposal_service),
) -> ChangeProposalResponse:
    req = body or RejectProposalRequest()
    proposal = await proposal_service.reject_proposal(
        uow, user=current_user, proposal_id=proposal_id, reason=req.reason
    )
    return ChangeProposalResponse.model_validate(proposal)
