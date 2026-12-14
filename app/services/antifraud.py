import time
import uuid
from dataclasses import dataclass
from decimal import Decimal

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.repositories.payments import PaymentRepository

_VELOCITY_KEY_PREFIX = "antifraud:velocity:"


@dataclass(frozen=True)
class AntifraudEvaluation:
    """Result of synchronous rule-based risk scoring."""

    risk_score: int
    triggered_rules: list[str]


class AntifraudService:
    """Computes payment risk scores using Redis sliding window and historical averages."""

    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self._session = session
        self._redis = redis
        self._payments = PaymentRepository(session)

    async def evaluate(
        self,
        *,
        tx_id: uuid.UUID,
        sender_id: uuid.UUID,
        amount: Decimal,
    ) -> AntifraudEvaluation:
        """Evaluate anti-fraud rules and return clamped 0-100 risk score."""
        score = 0
        triggered_rules: list[str] = []

        # 1. Velocity rule: > 3 transfers in the last 60 seconds (Redis ZSET sliding window)
        velocity_count = await self._record_and_count_velocity(sender_id=sender_id, tx_id=tx_id)
        if velocity_count > settings.ANTIFRAUD_VELOCITY_MAX_TX:
            score += 45
            triggered_rules.append("VELOCITY_SPIKE")

        # 2. Large amount rule
        if amount >= settings.ANTIFRAUD_LARGE_AMOUNT_THRESHOLD:
            score += 40
            triggered_rules.append("LARGE_AMOUNT")

        # 3. Anomaly spike rule (> 3x historical completed average)
        avg_amount = await self._payments.get_avg_completed_amount(sender_id)
        if avg_amount is not None and avg_amount > Decimal("0") and amount > avg_amount * 3:
            score += 35
            triggered_rules.append("AMOUNT_ANOMALY_3X_AVG")

        return AntifraudEvaluation(
            risk_score=min(score, 100),
            triggered_rules=triggered_rules,
        )

    async def _record_and_count_velocity(
        self,
        *,
        sender_id: uuid.UUID,
        tx_id: uuid.UUID,
    ) -> int:
        now_ts = time.time()
        window_start = now_ts - settings.ANTIFRAUD_VELOCITY_WINDOW_SECONDS
        key = f"{_VELOCITY_KEY_PREFIX}{sender_id}"

        pipe = self._redis.pipeline()
        pipe.zremrangebyscore(key, "-inf", window_start)
        pipe.zadd(key, {f"{now_ts}:{tx_id}": now_ts})
        pipe.zcard(key)
        pipe.expire(key, settings.ANTIFRAUD_VELOCITY_WINDOW_SECONDS + 10)
        results = await pipe.execute()
        return int(results[2])
