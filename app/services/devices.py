import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.core.security import validate_ecdsa_p256_public_key
from app.models.device import UserDevice
from app.repositories.devices import DeviceRepository


class DeviceService:
    """Business logic for Android ECDSA device enrollment and revocation."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._devices = DeviceRepository(session)

    async def enroll_device(
        self,
        *,
        user_id: uuid.UUID,
        device_id: str,
        public_key_pem: str,
    ) -> UserDevice:
        """Validate an ECDSA P-256 X.509 PEM key and enroll or re-bind the device."""
        normalized_pem = validate_ecdsa_p256_public_key(public_key_pem)
        existing = await self._devices.get_by_device_id(device_id)

        if existing is not None:
            if existing.user_id != user_id:
                raise ConflictError("Device is already enrolled by another user")
            device = await self._devices.reactivate(existing, normalized_pem)
        else:
            device = await self._devices.create(
                user_id=user_id,
                device_id=device_id,
                public_key_pem=normalized_pem,
            )

        await self._session.commit()
        return device

    async def list_devices(self, *, user_id: uuid.UUID) -> list[UserDevice]:
        """Return all devices belonging to the authenticated user."""
        return await self._devices.list_by_user(user_id)

    async def revoke_device(self, *, user_id: uuid.UUID, device_id: str) -> UserDevice:
        """Revoke an enrolled device owned by the authenticated user."""
        device = await self._devices.get_by_user_and_device_id(user_id, device_id)
        if device is None:
            raise NotFoundError("Device not found")

        revoked = await self._devices.revoke(device, datetime.now(UTC))
        await self._session.commit()
        return revoked
