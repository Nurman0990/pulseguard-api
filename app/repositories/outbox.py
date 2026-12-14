import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import OutboxStatus
from app.models.outbox import OutboxEvent


class OutboxRepository:
    """Database access for OutboxEvent entities."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        aggregate_id: uuid.UUID,
        event_type: str,
        payload: dict[str, Any],
    ) -> OutboxEvent:
        """Insert and flush a new PENDING outbox event."""
        event = OutboxEvent(
            aggregate_id=aggregate_id,
            event_type=event_type,
            payload=payload,
            status=OutboxStatus.PENDING,
        )
        self._session.add(event)
        await self._session.flush()
        return event

    async def claim_pending_batch(self, *, limit: int) -> list[OutboxEvent]:
        """Lock and return a batch of PENDING outbox events using SKIP LOCKED."""
        stmt = (
            select(OutboxEvent)
            .where(OutboxEvent.status == OutboxStatus.PENDING)
            .order_by(OutboxEvent.created_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def mark_published(self, event: OutboxEvent, *, published_at: datetime) -> None:
        """Mark an outbox event as PUBLISHED."""
        event.status = OutboxStatus.PUBLISHED
        event.published_at = published_at
        await self._session.flush()

    async def mark_retry_or_failed(self, event: OutboxEvent, *, max_retries: int) -> None:
        """Increment retry count and transition to FAILED when retries are exhausted."""
        event.retry_count += 1
        if event.retry_count >= max_retries:
            event.status = OutboxStatus.FAILED
        await self._session.flush()
