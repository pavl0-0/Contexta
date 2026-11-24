from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_current_user, get_device_service, get_uow
from app.db.models.user import User
from app.db.uow import AsyncUnitOfWork
from app.schemas.device import (
    CreatePairingCodeRequest,
    DeskDeviceResponse,
    PairDeviceRequest,
    PairDeviceResponse,
    PairingCodeResponse,
    UpdateDeviceRequest,
)
from app.services.device_service import DeviceService

router = APIRouter(prefix="/devices", tags=["Desk Devices (ESP32)"])


@router.post(
    "/pairing-code",
    response_model=PairingCodeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a one-time 6-digit pairing code for an ESP32 desk module (MF-1)",
)
async def create_pairing_code(
    body: CreatePairingCodeRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    device_service: DeviceService = Depends(get_device_service),
) -> PairingCodeResponse:
    result = await device_service.generate_pairing_code(
        uow, user_id=current_user.id, device_name=body.device_name
    )
    return PairingCodeResponse(
        code=result.code, device_name=result.device_name, expires_at=result.expires_at
    )


@router.post(
    "/pair",
    response_model=PairDeviceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Exchange a 6-digit pairing code for a scoped context:write device token (MF-1, BR-C-02)",
)
async def pair_device(
    body: PairDeviceRequest,
    uow: AsyncUnitOfWork = Depends(get_uow),
    device_service: DeviceService = Depends(get_device_service),
) -> PairDeviceResponse:
    result = await device_service.pair_device(
        uow,
        pairing_code=body.pairing_code,
        hardware_uid=body.hardware_uid,
        firmware_version=body.firmware_version,
    )
    return PairDeviceResponse(
        device=DeskDeviceResponse.model_validate(result.device),
        device_token=result.device_token,
        scope=result.device.token_scope,
    )


@router.get(
    "",
    response_model=list[DeskDeviceResponse],
    summary="List all paired desk modules for the authenticated user",
)
async def list_devices(
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    device_service: DeviceService = Depends(get_device_service),
) -> list[DeskDeviceResponse]:
    devices = await device_service.list_devices(uow, user_id=current_user.id)
    return [DeskDeviceResponse.model_validate(d) for d in devices]


@router.patch(
    "/{device_id}",
    response_model=DeskDeviceResponse,
    summary="Configure desk module name and ambient light/inactivity thresholds (MF-11, BR-I-03)",
)
async def update_device(
    device_id: uuid.UUID,
    body: UpdateDeviceRequest,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    device_service: DeviceService = Depends(get_device_service),
) -> DeskDeviceResponse:
    device = await device_service.update_device(
        uow,
        user_id=current_user.id,
        device_id=device_id,
        name=body.name,
        light_threshold_lux=body.light_threshold_lux,
        inactivity_timeout_minutes=body.inactivity_timeout_minutes,
    )
    return DeskDeviceResponse.model_validate(device)


@router.post(
    "/{device_id}/revoke",
    response_model=DeskDeviceResponse,
    summary="Revoke a paired desk module token",
)
async def revoke_device(
    device_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    device_service: DeviceService = Depends(get_device_service),
) -> DeskDeviceResponse:
    device = await device_service.revoke_device(uow, user_id=current_user.id, device_id=device_id)
    return DeskDeviceResponse.model_validate(device)


@router.delete(
    "/{device_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Unpair and remove a desk module",
)
async def delete_device(
    device_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    uow: AsyncUnitOfWork = Depends(get_uow),
    device_service: DeviceService = Depends(get_device_service),
) -> Response:
    await device_service.delete_device(uow, user_id=current_user.id, device_id=device_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
