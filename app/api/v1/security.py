import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db_session
from app.core.redis import get_redis
from app.models.user import User
from app.schemas.payments import TransactionResponse
from app.schemas.security import ConfirmPaymentRequest, SecurityAlertResponse
from app.services.security_confirm import SecurityConfirmService

router = APIRouter(tags=["security"])


def _get_security_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> SecurityConfirmService:
    return SecurityConfirmService(session=session, redis=redis)


@router.get(
    "/security/alerts",
    response_model=list[SecurityAlertResponse],
    status_code=status.HTTP_200_OK,
    summary="List active biometric security alerts",
)
async def list_security_alerts(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SecurityConfirmService, Depends(_get_security_service)],
) -> list[SecurityAlertResponse]:
    """Return active, unexpired biometric challenges for the authenticated user."""
    return await service.list_active_alerts(user_id=current_user.id)


@router.post(
    "/payments/{tx_id}/confirm",
    response_model=TransactionResponse,
    status_code=status.HTTP_200_OK,
    summary="Confirm a flagged payment with ECDSA signature",
)
async def confirm_payment(
    tx_id: uuid.UUID,
    payload: ConfirmPaymentRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SecurityConfirmService, Depends(_get_security_service)],
) -> TransactionResponse:
    """Verify ECDSA P-256 signature over canonical payload and complete transfer."""
    tx = await service.confirm_payment(
        user_id=current_user.id,
        tx_id=tx_id,
        device_id=payload.device_id,
        nonce=payload.nonce,
        signature_b64=payload.signature_b64,
    )
    return TransactionResponse.model_validate(tx)


@router.post(
    "/payments/{tx_id}/reject",
    response_model=TransactionResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject a flagged payment",
)
async def reject_payment(
    tx_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SecurityConfirmService, Depends(_get_security_service)],
) -> TransactionResponse:
    """Reject an awaiting-biometric payment and release held funds."""
    tx = await service.reject_payment(user_id=current_user.id, tx_id=tx_id)
    return TransactionResponse.model_validate(tx)
