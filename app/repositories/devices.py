import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.device import UserDevice


class DeviceRepository:
    """Database access for UserDevice entities."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_device_id(self, device_id: str) -> UserDevice | None:
        """Fetch a device by its client-supplied hardware/installation ID."""
        stmt = select(UserDevice).where(UserDevice.device_id == device_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_user_and_device_id(
        self,
        user_id: uuid.UUID,
        device_id: str,
    ) -> UserDevice | None:
        """Fetch a device owned by a specific user."""
        stmt = select(UserDevice).where(
            UserDevice.user_id == user_id,
            UserDevice.device_id == device_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_user(self, user_id: uuid.UUID) -> list[UserDevice]:
        """Return all devices registered to a user, newest first."""
        stmt = (
            select(UserDevice)
            .where(UserDevice.user_id == user_id)
            .order_by(UserDevice.created_at.desc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_latest_active_by_user(self, user_id: uuid.UUID) -> UserDevice | None:
        """Return the most recently enrolled active device for a user."""
        stmt = (
            select(UserDevice)
            .where(UserDevice.user_id == user_id, UserDevice.is_active.is_(True))
            .order_by(UserDevice.created_at.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        user_id: uuid.UUID,
        device_id: str,
        public_key_pem: str,
    ) -> UserDevice:
        """Insert and flush a new device record."""
        device = UserDevice(
            user_id=user_id,
            device_id=device_id,
            public_key_pem=public_key_pem,
            is_active=True,
        )
        self._session.add(device)
        await self._session.flush()
        return device

    async def reactivate(self, device: UserDevice, public_key_pem: str) -> UserDevice:
        """Replace a device's public key and mark it active."""
        device.public_key_pem = public_key_pem
        device.is_active = True
        device.revoked_at = None
        await self._session.flush()
        return device

    async def revoke(self, device: UserDevice, revoked_at: datetime) -> UserDevice:
        """Deactivate a device and record its revocation timestamp."""
        device.is_active = False
        device.revoked_at = revoked_at
        await self._session.flush()
        return device
