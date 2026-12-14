import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.device import UserDevice
from app.models.enums import TransactionStatus
from app.models.security_challenge import SecurityChallenge
from app.models.transaction import Transaction


class SecurityChallengeRepository:
    """Database access for SecurityChallenge entities."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        transaction_id: uuid.UUID,
        device_id: uuid.UUID,
        nonce: str,
        canonical_payload: str,
        expires_at: datetime,
    ) -> SecurityChallenge:
        """Insert and flush a new security challenge."""
        challenge = SecurityChallenge(
            transaction_id=transaction_id,
            device_id=device_id,
            nonce=nonce,
            canonical_payload=canonical_payload,
            expires_at=expires_at,
        )
        self._session.add(challenge)
        await self._session.flush()
        return challenge

    async def get_by_tx_and_nonce_for_update(
        self,
        *,
        transaction_id: uuid.UUID,
        nonce: str,
    ) -> SecurityChallenge | None:
        """Fetch and lock a challenge matching transaction_id and nonce."""
        stmt = (
            select(SecurityChallenge)
            .where(
                SecurityChallenge.transaction_id == transaction_id,
                SecurityChallenge.nonce == nonce,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_latest_for_tx_for_update(
        self,
        transaction_id: uuid.UUID,
    ) -> SecurityChallenge | None:
        """Fetch and lock the latest challenge for a transaction."""
        stmt = (
            select(SecurityChallenge)
            .where(SecurityChallenge.transaction_id == transaction_id)
            .order_by(SecurityChallenge.expires_at.desc())
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_active_alerts_for_user(
        self,
        *,
        user_id: uuid.UUID,
        now: datetime,
    ) -> list[tuple[SecurityChallenge, Transaction, UserDevice]]:
        """Return active, unexpired, unused biometric challenges for a user."""
        stmt = (
            select(SecurityChallenge, Transaction, UserDevice)
            .join(Transaction, SecurityChallenge.transaction_id == Transaction.id)
            .join(UserDevice, SecurityChallenge.device_id == UserDevice.id)
            .where(
                Transaction.sender_id == user_id,
                Transaction.status == TransactionStatus.AWAITING_BIOMETRIC,
                SecurityChallenge.used_at.is_(None),
                SecurityChallenge.expires_at > now,
            )
            .order_by(Transaction.created_at.desc())
        )
        result = await self._session.execute(stmt)
        return [(row[0], row[1], row[2]) for row in result.all()]
