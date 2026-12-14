from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db_session
from app.models.user import User
from app.schemas.devices import DeviceEnrollRequest, DeviceResponse
from app.services.devices import DeviceService

router = APIRouter(prefix="/devices", tags=["devices"])


def _get_device_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DeviceService:
    return DeviceService(session=session)


@router.post(
    "/enroll",
    response_model=DeviceResponse,
    status_code=status.HTTP_200_OK,
    summary="Enroll or re-bind an Android ECDSA P-256 device",
)
async def enroll_device(
    payload: DeviceEnrollRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[DeviceService, Depends(_get_device_service)],
) -> DeviceResponse:
    """Bind an ECDSA P-256 public key to the authenticated user's device."""
    device = await service.enroll_device(
        user_id=current_user.id,
        device_id=payload.device_id,
        public_key_pem=payload.public_key_pem,
    )
    return DeviceResponse.model_validate(device)


@router.get(
    "",
    response_model=list[DeviceResponse],
    status_code=status.HTTP_200_OK,
    summary="List enrolled devices",
)
async def list_devices(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[DeviceService, Depends(_get_device_service)],
) -> list[DeviceResponse]:
    """Return all devices registered to the authenticated user."""
    devices = await service.list_devices(user_id=current_user.id)
    return [DeviceResponse.model_validate(d) for d in devices]


@router.delete(
    "/{device_id}",
    response_model=DeviceResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke an enrolled device",
)
async def revoke_device(
    device_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[DeviceService, Depends(_get_device_service)],
) -> DeviceResponse:
    """Deactivate a paired device so it can no longer sign biometric challenges."""
    device = await service.revoke_device(user_id=current_user.id, device_id=device_id)
    return DeviceResponse.model_validate(device)
