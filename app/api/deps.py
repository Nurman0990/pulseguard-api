from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import UnauthorizedError
from app.core.redis import get_redis
from app.models.user import User
from app.services.auth import AuthService

_bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> User:
    """Authenticate request via Bearer JWT access token and return the User."""
    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("Missing bearer token")

    service = AuthService(session=session, redis=redis)
    return await service.get_user_by_access_token(credentials.credentials)
