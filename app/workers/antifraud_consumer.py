import asyncio
import json
import uuid
from datetime import UTC, datetime

import structlog
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.structs import ConsumerRecord
from redis.asyncio import Redis

from app.core.config import settings
from app.core.database import async_session_factory, close_db
from app.core.logging import configure_logging
from app.core.redis import close_redis, init_redis
from app.services.antifraud_processor import AntifraudProcessorService

logger = structlog.get_logger(__name__)

_MAX_MESSAGE_RETRIES = 3


async def send_to_dlq(
    producer: AIOKafkaProducer,
    *,
    raw_value: bytes | None,
    error: str,
) -> None:
    """Publish a poisoned or failed message to the dead-letter queue topic."""
    dlq_payload = {
        "original_payload": raw_value.decode("utf-8", errors="replace") if raw_value else None,
        "error": error,
        "timestamp": datetime.now(UTC).isoformat(),
    }
    await producer.send_and_wait(
        settings.KAFKA_TOPIC_PAYMENTS_DLQ,
        value=json.dumps(dlq_payload).encode("utf-8"),
    )


async def handle_record(
    record: ConsumerRecord[bytes, bytes],
    *,
    redis: Redis,
    dlq_producer: AIOKafkaProducer,
) -> None:
    """Process a single Kafka message with retries and DLQ fallback."""
    try:
        if record.value is None:
            raise ValueError("Empty Kafka message payload")
        payload = json.loads(record.value.decode("utf-8"))
        tx_id = uuid.UUID(str(payload["transaction_id"]))
    except Exception as exc:
        logger.warning("antifraud_poison_message_to_dlq", error=str(exc))
        await send_to_dlq(dlq_producer, raw_value=record.value, error=str(exc))
        return

    last_error: str = ""
    for attempt in range(1, _MAX_MESSAGE_RETRIES + 1):
        try:
            async with async_session_factory() as session:
                service = AntifraudProcessorService(session=session, redis=redis)
                await service.process_payment_created(tx_id=tx_id)
            return
        except Exception as exc:
            last_error = str(exc)
            logger.warning(
                "antifraud_processing_retry",
                tx_id=str(tx_id),
                attempt=attempt,
                error=last_error,
            )
            await asyncio.sleep(0.1 * attempt)

    logger.error("antifraud_processing_exhausted_to_dlq", tx_id=str(tx_id), error=last_error)
    await send_to_dlq(dlq_producer, raw_value=record.value, error=last_error)


async def run_antifraud_consumer() -> None:
    """Run the Kafka Antifraud consumer loop with manual offset commits."""
    configure_logging(settings.LOG_LEVEL)
    redis = await init_redis()
    consumer = AIOKafkaConsumer(
        settings.KAFKA_TOPIC_PAYMENTS_CREATED,
        bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
        group_id=settings.KAFKA_ANTIFRAUD_GROUP_ID,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    dlq_producer = AIOKafkaProducer(bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS)

    await dlq_producer.start()
    await consumer.start()
    logger.info("antifraud_consumer_started", topic=settings.KAFKA_TOPIC_PAYMENTS_CREATED)
    try:
        async for record in consumer:
            await handle_record(record, redis=redis, dlq_producer=dlq_producer)
            await consumer.commit()
    finally:
        await consumer.stop()
        await dlq_producer.stop()
        await close_redis()
        await close_db()
        logger.info("antifraud_consumer_stopped")


if __name__ == "__main__":
    asyncio.run(run_antifraud_consumer())
