from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.database import close_db, engine
from app.core.redis import close_redis, init_redis
from app.main import create_app


@pytest.fixture(autouse=True)
async def clean_state() -> AsyncIterator[None]:
    """Ensure a clean PostgreSQL & Redis state and fresh event-loop pools per test."""
    redis_client = await init_redis()
    await redis_client.flushdb()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE security_challenges, outbox_events, transactions, "
                "user_devices, users RESTART IDENTITY CASCADE"
            )
        )
    await close_redis()
    await close_db()
    try:
        yield
    finally:
        await close_redis()
        await close_db()


@pytest.fixture
async def api_client() -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient wired to the FastAPI app against real Postgres & Redis."""
    await init_redis()
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
