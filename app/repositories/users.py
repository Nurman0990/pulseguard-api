import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


class UserRepository:
    """Database access for User entities."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        """Fetch a user by primary key."""
        stmt = select(User).where(User.id == user_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """Fetch a user by email address."""
        stmt = select(User).where(User.email == email)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_for_update(self, user_id: uuid.UUID) -> User | None:
        """Fetch a user row with a PostgreSQL FOR UPDATE row-level lock."""
        stmt = (
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_many_for_update(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, User]:
        """Lock multiple user rows strictly in ascending UUID order to prevent deadlocks."""
        sorted_ids = sorted(set(user_ids))
        if not sorted_ids:
            return {}
        stmt = (
            select(User)
            .where(User.id.in_(sorted_ids))
            .order_by(User.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return {user.id: user for user in result.scalars().all()}

    async def create(
        self,
        *,
        email: str,
        password_hash: str,
        balance: Decimal,
        currency: str,
    ) -> User:
        """Insert and flush a new user record."""
        user = User(
            email=email,
            password_hash=password_hash,
            balance=balance,
            held_balance=Decimal("0.00"),
            currency=currency,
        )
        self._session.add(user)
        await self._session.flush()
        return user
