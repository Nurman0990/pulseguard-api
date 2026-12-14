import json
from datetime import UTC, datetime

import structlog
from aiokafka import AIOKafkaProducer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.repositories.outbox import OutboxRepository

logger = structlog.get_logger(__name__)


class OutboxPublisherService:
    """Polls PENDING outbox events and publishes them to Apache Kafka."""

    def __init__(self, session: AsyncSession, producer: AIOKafkaProducer) -> None:
        self._session = session
        self._producer = producer
        self._outbox = OutboxRepository(session)

    async def process_batch(self, *, batch_size: int | None = None) -> int:
        """Claim and publish a batch of PENDING outbox events; return published count."""
        limit = batch_size if batch_size is not None else settings.OUTBOX_BATCH_SIZE
        events = await self._outbox.claim_pending_batch(limit=limit)
        if not events:
            await self._session.rollback()
            return 0

        published_count = 0
        for event in events:
            partition_key = str(event.payload.get("sender_id") or event.aggregate_id).encode(
                "utf-8"
            )
            value_bytes = json.dumps(event.payload).encode("utf-8")
            try:
                await self._producer.send_and_wait(
                    event.event_type,
                    value=value_bytes,
                    key=partition_key,
                )
                await self._outbox.mark_published(event, published_at=datetime.now(UTC))
                published_count += 1
            except Exception:
                logger.exception(
                    "outbox_publish_failed",
                    event_id=str(event.id),
                    event_type=event.event_type,
                    retry_count=event.retry_count,
                )
                await self._outbox.mark_retry_or_failed(
                    event,
                    max_retries=settings.OUTBOX_MAX_RETRIES,
                )

        await self._session.commit()
        return published_count
