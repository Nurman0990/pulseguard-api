import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.analytics import AnalyticsRepository
from app.schemas.analytics import SpendingSummaryResponse


class AnalyticsService:
    """Business service for user spending analytics."""

    def __init__(self, session: AsyncSession) -> None:
        self._analytics = AnalyticsRepository(session)

    async def get_spending_summary(
        self,
        *,
        user_id: uuid.UUID,
        days: int,
    ) -> SpendingSummaryResponse:
        """Compute daily spending window metrics and top-5 recipients."""
        daily_series = await self._analytics.get_daily_spending_series(
            sender_id=user_id,
            days=days,
        )
        top_recipients = await self._analytics.get_top_recipients(
            sender_id=user_id,
            days=days,
        )
        return SpendingSummaryResponse(
            days=days,
            daily_series=daily_series,
            top_recipients=top_recipients,
        )
