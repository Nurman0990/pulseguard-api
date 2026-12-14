import asyncio

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.database import check_db_health
from app.core.redis import check_redis_health

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Liveness probe response."""

    status: str


class ReadinessResponse(BaseModel):
    """Readiness probe response with dependency checks."""

    status: str
    postgres: str
    redis: str


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Liveness probe",
)
async def health() -> HealthResponse:
    """Return 200 OK if the application process is alive."""
    return HealthResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_200_OK: {"model": ReadinessResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse},
    },
    summary="Readiness probe",
)
async def ready() -> JSONResponse:
    """Verify PostgreSQL and Redis connectivity before accepting traffic."""
    db_ok, redis_ok = await asyncio.gather(check_db_health(), check_redis_health())

    all_ok = db_ok and redis_ok
    payload = ReadinessResponse(
        status="ready" if all_ok else "unavailable",
        postgres="ok" if db_ok else "error",
        redis="ok" if redis_ok else "error",
    )
    http_status = status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_status, content=payload.model_dump())
