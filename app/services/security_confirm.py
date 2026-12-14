import json
import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ConflictError, ForbiddenError, GoneError, NotFoundError
from app.core.security import verify_ecdsa_p256_signature
from app.models.enums import TransactionStatus
from app.models.transaction import Transaction
from app.repositories.challenges import SecurityChallengeRepository
from app.repositories.devices import DeviceRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.payments import PaymentRepository
from app.repositories.users import UserRepository
from app.schemas.security import SecurityAlertResponse
from app.services.antifraud_processor import user_alerts_channel


class SecurityConfirmService:
    """Handles active security alerts, ECDSA biometric confirmation, and rejection."""

    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self._session = session
        self._redis = redis
        self._users = UserRepository(session)
        self._devices = DeviceRepository(session)
        self._payments = PaymentRepository(session)
        self._challenges = SecurityChallengeRepository(session)
        self._outbox = OutboxRepository(session)

    async def list_active_alerts(self, *, user_id: uuid.UUID) -> list[SecurityAlertResponse]:
        """Return all active, unexpired, unused biometric challenges for the user."""
        rows = await self._challenges.list_active_alerts_for_user(
            user_id=user_id,
            now=datetime.now(UTC),
        )
        return [
            SecurityAlertResponse(
                tx_id=tx.id,
                amount=tx.amount,
                currency=tx.currency,
                recipient_id=tx.recipient_id,
                risk_score=tx.risk_score,
                ai_verdict=tx.ai_verdict,
                device_id=device.device_id,
                nonce=challenge.nonce,
                canonical_payload=challenge.canonical_payload,
                expires_at=challenge.expires_at,
            )
            for challenge, tx, device in rows
        ]

    async def confirm_payment(
        self,
        *,
        user_id: uuid.UUID,
        tx_id: uuid.UUID,
        device_id: str,
        nonce: str,
        signature_b64: str,
    ) -> Transaction:
        """Verify ECDSA P-256 signature and atomically complete the flagged payment."""
        now = datetime.now(UTC)

        tx = await self._payments.get_by_id_for_update(tx_id)
        if tx is None:
            raise NotFoundError("Transaction not found")
        if tx.sender_id != user_id:
            raise ForbiddenError("You do not have access to confirm this transaction")

        challenge = await self._challenges.get_by_tx_and_nonce_for_update(
            transaction_id=tx_id,
            nonce=nonce,
        )
        if challenge is None:
            raise ForbiddenError("Security challenge not found")
        if challenge.used_at is not None:
            raise ConflictError("Security challenge has already been used")
        if tx.status != TransactionStatus.AWAITING_BIOMETRIC:
            raise ConflictError("Transaction is not awaiting biometric confirmation")

        device = await self._devices.get_by_user_and_device_id(user_id, device_id)
        if device is None or not device.is_active or challenge.device_id != device.id:
            raise ForbiddenError("Active paired device mismatch")

        if challenge.expires_at <= now:
            raise GoneError("Security challenge has expired")

        is_valid = verify_ecdsa_p256_signature(
            public_key_pem=device.public_key_pem,
            canonical_payload=challenge.canonical_payload,
            signature_b64=signature_b64,
        )
        if not is_valid:
            raise ForbiddenError("Invalid ECDSA signature")

        challenge.used_at = now
        users = await self._users.get_many_for_update([tx.sender_id, tx.recipient_id])
        sender = users[tx.sender_id]
        recipient = users[tx.recipient_id]

        sender.held_balance -= tx.amount
        recipient.balance += tx.amount
        tx.status = TransactionStatus.COMPLETED

        await self._outbox.create(
            aggregate_id=tx.id,
            event_type=settings.KAFKA_TOPIC_PAYMENTS_CONFIRMED,
            payload={
                "transaction_id": str(tx.id),
                "sender_id": str(tx.sender_id),
                "recipient_id": str(tx.recipient_id),
                "amount": f"{tx.amount:.2f}",
                "currency": tx.currency,
                "confirmed_at": now.isoformat(),
            },
        )
        await self._session.commit()
        await self._session.refresh(tx)

        alert = {
            "type": "payment.completed",
            "tx_id": str(tx.id),
            "amount": f"{tx.amount:.2f}",
            "currency": tx.currency,
            "recipient_id": str(tx.recipient_id),
            "risk_score": tx.risk_score,
        }
        await self._redis.publish(user_alerts_channel(tx.sender_id), json.dumps(alert))
        return tx

    async def reject_payment(
        self,
        *,
        user_id: uuid.UUID,
        tx_id: uuid.UUID,
    ) -> Transaction:
        """Reject a flagged payment and return held funds back to available balance."""
        now = datetime.now(UTC)

        tx = await self._payments.get_by_id_for_update(tx_id)
        if tx is None:
            raise NotFoundError("Transaction not found")
        if tx.sender_id != user_id:
            raise ForbiddenError("You do not have access to reject this transaction")
        if tx.status != TransactionStatus.AWAITING_BIOMETRIC:
            raise ConflictError("Transaction is not awaiting biometric confirmation")

        sender = await self._users.get_for_update(tx.sender_id)
        if sender is None:
            raise NotFoundError("Sender user not found")

        sender.held_balance -= tx.amount
        sender.balance += tx.amount
        tx.status = TransactionStatus.REJECTED

        challenge = await self._challenges.get_latest_for_tx_for_update(tx.id)
        if challenge is not None and challenge.used_at is None:
            challenge.used_at = now

        await self._session.commit()
        await self._session.refresh(tx)
        return tx
