from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import get_current_user
from app.models.user import User
from app.schemas.payments import WalletResponse

router = APIRouter(prefix="/wallet", tags=["wallet"])


@router.get(
    "/me",
    response_model=WalletResponse,
    status_code=status.HTTP_200_OK,
    summary="Get authenticated user's wallet balances",
)
async def get_my_wallet(
    current_user: Annotated[User, Depends(get_current_user)],
) -> WalletResponse:
    """Return available and held balances for the authenticated user."""
    return WalletResponse.model_validate(current_user)
