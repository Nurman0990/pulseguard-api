import uuid

from redis.asyncio import Redis
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ConflictError, UnauthorizedError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.repositories.users import UserRepository

_REFRESH_JTI_PREFIX = "auth:refresh_jti:"


class AuthService:
    """Authentication, token rotation, and user registration service."""

    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self._session = session
        self._redis = redis
        self._users = UserRepository(session)

    async def register(self, *, email: str, password: str) -> User:
        """Register a new user with sandbox initial balance."""
        normalized_email = email.strip().lower()
        existing = await self._users.get_by_email(normalized_email)
        if existing is not None:
            raise ConflictError("User with this email already exists")

        user = await self._users.create(
            email=normalized_email,
            password_hash=hash_password(password),
            balance=settings.SANDBOX_INITIAL_BALANCE,
            currency=settings.SANDBOX_CURRENCY,
        )
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("User with this email already exists") from exc
        return user

    async def login(self, *, email: str, password: str) -> tuple[str, str]:
        """Authenticate user credentials and issue an access/refresh token pair."""
        normalized_email = email.strip().lower()
        user = await self._users.get_by_email(normalized_email)
        if user is None or not verify_password(password, user.password_hash):
            raise UnauthorizedError("Invalid email or password")

        return await self._issue_token_pair(user.id)

    async def refresh(self, *, refresh_token: str) -> tuple[str, str]:
        """Rotate a refresh token; reject any previously used or revoked token."""
        payload = decode_token(refresh_token, expected_type="refresh")
        jti_key = f"{_REFRESH_JTI_PREFIX}{payload.jti}"

        # Atomic delete ensures a refresh token can only be consumed once even under concurrency.
        deleted = await self._redis.delete(jti_key)
        if deleted == 0:
            raise UnauthorizedError("Refresh token is invalid or has already been used")

        user = await self._users.get_by_id(payload.sub)
        if user is None:
            raise UnauthorizedError("User not found")

        return await self._issue_token_pair(user.id)

    async def logout(self, *, refresh_token: str) -> None:
        """Revoke a refresh token in Redis."""
        payload = decode_token(refresh_token, expected_type="refresh")
        await self._redis.delete(f"{_REFRESH_JTI_PREFIX}{payload.jti}")

    async def get_user_by_access_token(self, access_token: str) -> User:
        """Resolve and validate the authenticated user from a JWT access token."""
        payload = decode_token(access_token, expected_type="access")
        user = await self._users.get_by_id(payload.sub)
        if user is None:
            raise UnauthorizedError("User not found")
        return user

    async def _issue_token_pair(self, user_id: uuid.UUID) -> tuple[str, str]:
        access_token = create_access_token(user_id)
        refresh_token, jti, ttl_seconds = create_refresh_token(user_id)
        await self._redis.set(
            f"{_REFRESH_JTI_PREFIX}{jti}",
            str(user_id),
            ex=ttl_seconds,
        )
        return access_token, refresh_token
