import uuid
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.analytics import DailySpendingPoint, TopRecipientItem

_DAILY_SERIES_SQL = text("""
WITH daily_spending AS (
    SELECT
        DATE(created_at AT TIME ZONE 'UTC') AS day,
        SUM(amount) AS daily_total,
        COUNT(*)::int AS tx_count
    FROM transactions
    WHERE sender_id = :sender_id
      AND status = 'COMPLETED'
      AND created_at >= NOW() - make_interval(days => :days)
    GROUP BY DATE(created_at AT TIME ZONE 'UTC')
)
SELECT
    day,
    daily_total,
    tx_count,
    ROUND(
        AVG(daily_total) OVER (
            ORDER BY day
            ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
        ),
        2
    ) AS moving_avg_7d,
    daily_total - LAG(daily_total) OVER (ORDER BY day) AS delta_from_prev_day
FROM daily_spending
ORDER BY day ASC
""")

_TOP_RECIPIENTS_SQL = text("""
WITH recipient_totals AS (
    SELECT
        t.recipient_id,
        u.email AS recipient_email,
        SUM(t.amount) AS total_sent,
        COUNT(*)::int AS tx_count
    FROM transactions t
    JOIN users u ON u.id = t.recipient_id
    WHERE t.sender_id = :sender_id
      AND t.status = 'COMPLETED'
      AND t.created_at >= NOW() - make_interval(days => :days)
    GROUP BY t.recipient_id, u.email
),
ranked_recipients AS (
    SELECT
        recipient_id,
        recipient_email,
        total_sent,
        tx_count,
        DENSE_RANK() OVER (ORDER BY total_sent DESC)::int AS rank
    FROM recipient_totals
)
SELECT recipient_id, recipient_email, total_sent, tx_count, rank
FROM ranked_recipients
WHERE rank <= 5
ORDER BY rank ASC, total_sent DESC
LIMIT 5
""")


class AnalyticsRepository:
    """SQL analytics queries using PostgreSQL CTEs and window functions."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_daily_spending_series(
        self,
        *,
        sender_id: uuid.UUID,
        days: int,
    ) -> list[DailySpendingPoint]:
        """Return daily spending, 7-day moving average, and day-over-day delta."""
        result = await self._session.execute(
            _DAILY_SERIES_SQL,
            {"sender_id": sender_id, "days": days},
        )
        return [
            DailySpendingPoint(
                day=row.day,
                daily_total=Decimal(str(row.daily_total)).quantize(Decimal("0.01")),
                tx_count=int(row.tx_count),
                moving_avg_7d=Decimal(str(row.moving_avg_7d)).quantize(Decimal("0.01")),
                delta_from_prev_day=(
                    Decimal(str(row.delta_from_prev_day)).quantize(Decimal("0.01"))
                    if row.delta_from_prev_day is not None
                    else None
                ),
            )
            for row in result.all()
        ]

    async def get_top_recipients(
        self,
        *,
        sender_id: uuid.UUID,
        days: int,
    ) -> list[TopRecipientItem]:
        """Return top-5 recipients ranked with DENSE_RANK."""
        result = await self._session.execute(
            _TOP_RECIPIENTS_SQL,
            {"sender_id": sender_id, "days": days},
        )
        return [
            TopRecipientItem(
                recipient_id=row.recipient_id,
                recipient_email=str(row.recipient_email),
                total_sent=Decimal(str(row.total_sent)).quantize(Decimal("0.01")),
                tx_count=int(row.tx_count),
                rank=int(row.rank),
            )
            for row in result.all()
        ]
