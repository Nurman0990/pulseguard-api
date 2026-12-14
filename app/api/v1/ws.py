import asyncio
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import UnauthorizedError
from app.core.redis import get_redis
from app.services.antifraud_processor import user_alerts_channel
from app.services.auth import AuthService

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/ws", tags=["websocket"])


def _extract_ws_token(websocket: WebSocket, query_token: str | None) -> str | None:
    auth_header = websocket.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return query_token


@router.websocket("/alerts")
async def ws_alerts(
    websocket: WebSocket,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    redis: Annotated[Redis, Depends(get_redis)],
    token: Annotated[str | None, Query()] = None,
) -> None:
    """Stream real-time payment and biometric challenge alerts over WebSocket."""
    raw_token = _extract_ws_token(websocket, token)
    if not raw_token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        user = await AuthService(session=session, redis=redis).get_user_by_access_token(raw_token)
    except UnauthorizedError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    pubsub = redis.pubsub()
    channel = user_alerts_channel(user.id)
    await pubsub.subscribe(channel)
    logger.info("ws_alerts_connected", user_id=str(user.id))

    async def _forward_pubsub() -> None:
        while True:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if message is not None and message.get("type") == "message":
                data = message.get("data")
                if isinstance(data, bytes):
                    await websocket.send_text(data.decode("utf-8"))
                elif isinstance(data, str):
                    await websocket.send_text(data)
            await asyncio.sleep(0.05)

    async def _listen_client() -> None:
        while True:
            text_data = await websocket.receive_text()
            if text_data.strip().lower() == "ping":
                await websocket.send_text("pong")

    forward_task = asyncio.create_task(_forward_pubsub())
    listen_task = asyncio.create_task(_listen_client())
    try:
        done, pending = await asyncio.wait(
            {forward_task, listen_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                raise exc
    except WebSocketDisconnect:
        pass
    finally:
        await pubsub.unsubscribe(channel)
        await pubsub.aclose()  # type: ignore[no-untyped-call]
        logger.info("ws_alerts_disconnected", user_id=str(user.id))
