from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_current_user, get_intent_service, get_uow
from app.db.models.enums import ChangeSource, IntentType
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.common import PaginatedResponse
from app.schemas.intent import (
    IntentResponse,
    SubmitIntentRequest,
    SubmitIntentResponse,
    VoiceStructureRequest,
    VoiceStructureResponse,
)
from app.schemas.proposal import ChangeProposalResponse
from app.schemas.task import TaskResponse
from app.services.intent_service import IntentService

router = APIRouter(tags=["Intents & Voice LLM"])


@router.post(
    "/voice/structure",
    response_model=VoiceStructureResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Structure a transcribed voice request via LLM into a Pending ChangeProposal (MF-8, MF-9, BR-C-01, BR-C-04)",
)
async def structure_voice_request(
    body: VoiceStructureRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    intent_service: IntentService = Depends(get_intent_service),
) -> VoiceStructureResponse:
    outcome = await intent_service.structure_voice_request(
        uow,
        user=current_user,
        transcript=body.transcript,
        active_profile_id=body.active_profile_id,
    )
    return VoiceStructureResponse(
        intent=IntentResponse.model_validate(outcome.intent),
        proposal=ChangeProposalResponse.model_validate(outcome.proposal),
        llm_status=outcome.llm_status,
        llm_model=outcome.llm_model,
        uncertain_fields=outcome.uncertain_fields,
    )


@router.post(
    "/intents",
    response_model=SubmitIntentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a typed intent through the unified intent pipeline (MF-3, BR-C-01)",
)
async def submit_intent(
    body: SubmitIntentRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    intent_service: IntentService = Depends(get_intent_service),
) -> SubmitIntentResponse:
    outcome = await intent_service.submit_intent(
        uow,
        user=current_user,
        intent_type=body.intent_type,
        source=body.source,
        payload=body.payload,
        raw_input=body.raw_input,
        target_task_id=body.target_task_id,
        target_profile_id=body.target_profile_id,
        field_confidences=body.field_confidences,
    )
    return SubmitIntentResponse(
        intent=IntentResponse.model_validate(outcome.intent),
        proposal=ChangeProposalResponse.model_validate(outcome.proposal)
        if outcome.proposal
        else None,
        task=TaskResponse.model_validate(outcome.task) if outcome.task else None,
        active_profile_id=outcome.active_profile_id,
    )


@router.get(
    "/intents",
    response_model=PaginatedResponse[IntentResponse],
    summary="List chronological intent log for the authenticated user (MF-3, MF-6)",
)
async def list_intents(
    intent_type: IntentType | None = Query(default=None),
    source: ChangeSource | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    intent_service: IntentService = Depends(get_intent_service),
) -> PaginatedResponse[IntentResponse]:
    items, total = await intent_service.list_intents(
        uow,
        user_id=current_user.id,
        intent_type=intent_type,
        source=source,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[IntentResponse](
        items=[IntentResponse.model_validate(i) for i in items],
        total=total,
        limit=limit,
        offset=offset,
    )
