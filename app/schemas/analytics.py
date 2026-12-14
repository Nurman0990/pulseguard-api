import uuid
from datetime import date
from decimal import Decimal

from pydantic import BaseModel


class DailySpendingPoint(BaseModel):
    """Daily aggregated outgoing completed spending with window metrics."""

    day: date
    daily_total: Decimal
    tx_count: int
    moving_avg_7d: Decimal
    delta_from_prev_day: Decimal | None


class TopRecipientItem(BaseModel):
    """Ranked top recipient for the user's outgoing completed transfers."""

    recipient_id: uuid.UUID
    recipient_email: str
    total_sent: Decimal
    tx_count: int
    rank: int


class SpendingSummaryResponse(BaseModel):
    """Analytics summary for a user's completed outgoing transfers."""

    days: int
    daily_series: list[DailySpendingPoint]
    top_recipients: list[TopRecipientItem]
