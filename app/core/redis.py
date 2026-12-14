import structlog
from redis.asyncio import Redis

from app.core.config import settings

logger = structlog.get_logger(__name__)

_redis_client: Redis | None = None


async def init_redis() -> Redis:
    """Create the shared async Redis client."""
    global _redis_client
    if _redis_client is None:
        _redis_client = Redis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
        )
    return _redis_client


def get_redis() -> Redis:
    """Return the active async Redis client."""
    if _redis_client is None:
        raise RuntimeError("Redis client is not initialized. Ensure lifespan ran.")
    return _redis_client


async def check_redis_health() -> bool:
    """Verify Redis connectivity by sending PING."""
    try:
        client = _redis_client if _redis_client is not None else await init_redis()
        result = await client.ping()
        return bool(result)
    except Exception:
        logger.exception("redis_healthcheck_failed")
        return False


async def close_redis() -> None:
    """Close the shared async Redis client and connection pool."""
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None
