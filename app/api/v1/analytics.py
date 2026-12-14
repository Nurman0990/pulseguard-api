from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db_session
from app.models.user import User
from app.schemas.analytics import SpendingSummaryResponse
from app.services.analytics import AnalyticsService

router = APIRouter(prefix="/analytics", tags=["analytics"])


def _get_analytics_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AnalyticsService:
    return AnalyticsService(session=session)


@router.get(
    "/spending-summary",
    response_model=SpendingSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Get spending analytics with CTE and window functions",
)
async def get_spending_summary(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AnalyticsService, Depends(_get_analytics_service)],
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> SpendingSummaryResponse:
    """Return daily spending moving averages, day-over-day deltas, and top-5 recipients."""
    return await service.get_spending_summary(user_id=current_user.id, days=days)
