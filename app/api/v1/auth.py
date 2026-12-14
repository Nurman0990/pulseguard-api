from typing import Annotated

from fastapi import APIRouter, Depends, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.redis import get_redis
from app.schemas.auth import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    TokenPairResponse,
    UserResponse,
)
from app.services.auth import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


def _get_auth_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> AuthService:
    return AuthService(session=session, redis=redis)


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user",
)
async def register(
    payload: RegisterRequest,
    service: Annotated[AuthService, Depends(_get_auth_service)],
) -> UserResponse:
    """Register a user and credit sandbox initial balance."""
    user = await service.register(email=payload.email, password=payload.password)
    return UserResponse.model_validate(user)


@router.post(
    "/login",
    response_model=TokenPairResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate and issue JWT tokens",
)
async def login(
    payload: LoginRequest,
    service: Annotated[AuthService, Depends(_get_auth_service)],
) -> TokenPairResponse:
    """Authenticate user credentials and return access and refresh tokens."""
    access_token, refresh_token = await service.login(
        email=payload.email,
        password=payload.password,
    )
    return TokenPairResponse(access_token=access_token, refresh_token=refresh_token)


@router.post(
    "/refresh",
    response_model=TokenPairResponse,
    status_code=status.HTTP_200_OK,
    summary="Rotate refresh token",
)
async def refresh(
    payload: RefreshRequest,
    service: Annotated[AuthService, Depends(_get_auth_service)],
) -> TokenPairResponse:
    """Exchange a valid unused refresh token for a new token pair."""
    access_token, refresh_token = await service.refresh(refresh_token=payload.refresh_token)
    return TokenPairResponse(access_token=access_token, refresh_token=refresh_token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke refresh token",
)
async def logout(
    payload: LogoutRequest,
    service: Annotated[AuthService, Depends(_get_auth_service)],
) -> None:
    """Revoke the supplied refresh token."""
    await service.logout(refresh_token=payload.refresh_token)
