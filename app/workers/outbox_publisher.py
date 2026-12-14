import asyncio

import structlog
from aiokafka import AIOKafkaProducer

from app.core.config import settings
from app.core.database import async_session_factory, close_db
from app.core.logging import configure_logging
from app.services.outbox import OutboxPublisherService

logger = structlog.get_logger(__name__)


async def process_once(producer: AIOKafkaProducer) -> int:
    """Execute a single outbox polling and publishing batch."""
    async with async_session_factory() as session:
        service = OutboxPublisherService(session=session, producer=producer)
        return await service.process_batch()


async def run_outbox_publisher() -> None:
    """Continuously poll PENDING outbox events and publish to Kafka."""
    configure_logging(settings.LOG_LEVEL)
    producer = AIOKafkaProducer(bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS)
    await producer.start()
    logger.info("outbox_publisher_started", bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS)
    try:
        while True:
            published = await process_once(producer)
            if published == 0:
                await asyncio.sleep(settings.OUTBOX_POLL_INTERVAL_SECONDS)
    finally:
        await producer.stop()
        await close_db()
        logger.info("outbox_publisher_stopped")


if __name__ == "__main__":
    asyncio.run(run_outbox_publisher())
