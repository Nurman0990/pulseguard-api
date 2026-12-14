from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.exceptions import NotFoundError
from app.main import create_app


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient wired to a fresh FastAPI app without real Redis startup."""
    with (
        patch("app.main.init_redis", new_callable=AsyncMock),
        patch("app.main.close_redis", new_callable=AsyncMock),
        patch("app.main.close_db", new_callable=AsyncMock),
    ):
        app = create_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as async_client:
            yield async_client


async def test_health_returns_ok(client: AsyncClient) -> None:
    """Liveness endpoint returns 200 OK."""
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_returns_200_when_dependencies_are_healthy(client: AsyncClient) -> None:
    """Readiness endpoint returns 200 when PostgreSQL and Redis are reachable."""
    with (
        patch("app.api.v1.health.check_db_health", new_callable=AsyncMock, return_value=True),
        patch("app.api.v1.health.check_redis_health", new_callable=AsyncMock, return_value=True),
    ):
        response = await client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "postgres": "ok",
        "redis": "ok",
    }


async def test_ready_returns_503_when_postgres_is_down(client: AsyncClient) -> None:
    """Readiness endpoint returns 503 when PostgreSQL check fails."""
    with (
        patch("app.api.v1.health.check_db_health", new_callable=AsyncMock, return_value=False),
        patch("app.api.v1.health.check_redis_health", new_callable=AsyncMock, return_value=True),
    ):
        response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "postgres": "error",
        "redis": "ok",
    }


async def test_ready_returns_503_when_redis_is_down(client: AsyncClient) -> None:
    """Readiness endpoint returns 503 when Redis check fails."""
    with (
        patch("app.api.v1.health.check_db_health", new_callable=AsyncMock, return_value=True),
        patch("app.api.v1.health.check_redis_health", new_callable=AsyncMock, return_value=False),
    ):
        response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "postgres": "ok",
        "redis": "error",
    }


async def test_domain_exception_handler_translates_domain_error() -> None:
    """Global domain exception handler maps DomainError to structured JSON HTTP response."""
    app = create_app()

    @app.get("/_test/not-found")
    async def raise_not_found() -> None:
        raise NotFoundError("Transaction not found", details={"tx_id": "123"})

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        response = await async_client.get("/_test/not-found")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Transaction not found",
            "details": {"tx_id": "123"},
        }
    }
