import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db_session
from app.core.redis import get_redis
from app.models.enums import TransactionStatus
from app.models.user import User
from app.schemas.payments import (
    CreatePaymentRequest,
    TransactionListResponse,
    TransactionResponse,
)
from app.services.payments import PaymentService

router = APIRouter(prefix="/payments", tags=["payments"])


def _get_payment_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> PaymentService:
    return PaymentService(session=session, redis=redis)


@router.post(
    "",
    response_model=TransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a payment transfer",
)
async def create_payment(
    payload: CreatePaymentRequest,
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=255),
    ],
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PaymentService, Depends(_get_payment_service)],
) -> TransactionResponse:
    """Reserve funds, create a PENDING_REVIEW transaction, and enqueue an outbox event."""
    tx = await service.create_payment(
        sender_id=current_user.id,
        idempotency_key=idempotency_key,
        recipient_id=payload.recipient_id,
        recipient_email=payload.recipient_email,
        amount=payload.amount,
        currency=payload.currency,
    )
    return TransactionResponse.model_validate(tx)


@router.get(
    "",
    response_model=TransactionListResponse,
    status_code=status.HTTP_200_OK,
    summary="List user transactions",
)
async def list_payments(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PaymentService, Depends(_get_payment_service)],
    status_filter: Annotated[TransactionStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TransactionListResponse:
    """List paginated incoming and outgoing transactions for the authenticated user."""
    items, total = await service.list_payments(
        user_id=current_user.id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return TransactionListResponse(
        items=[TransactionResponse.model_validate(tx) for tx in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{tx_id}",
    response_model=TransactionResponse,
    status_code=status.HTTP_200_OK,
    summary="Get payment details",
)
async def get_payment(
    tx_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PaymentService, Depends(_get_payment_service)],
) -> TransactionResponse:
    """Fetch a single transaction by ID for a participating user."""
    tx = await service.get_payment(user_id=current_user.id, tx_id=tx_id)
    return TransactionResponse.model_validate(tx)
