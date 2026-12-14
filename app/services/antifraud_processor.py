import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import structlog
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import build_canonical_payload
from app.models.enums import TransactionStatus
from app.repositories.challenges import SecurityChallengeRepository
from app.repositories.devices import DeviceRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.payments import PaymentRepository
from app.repositories.users import UserRepository
from app.services.ai_verdict import AIVerdictService
from app.services.antifraud import AntifraudService

logger = structlog.get_logger(__name__)


def user_alerts_channel(user_id: uuid.UUID) -> str:
    """Return Redis Pub/Sub channel name for a user's real-time alerts."""
    return f"user:{user_id}:alerts"


class AntifraudProcessorService:
    """Processes payments.created events, applies scoring, AI verdicts, and challenges."""

    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self._session = session
        self._redis = redis
        self._users = UserRepository(session)
        self._devices = DeviceRepository(session)
        self._payments = PaymentRepository(session)
        self._challenges = SecurityChallengeRepository(session)
        self._outbox = OutboxRepository(session)

    async def process_payment_created(self, *, tx_id: uuid.UUID) -> None:
        """Evaluate a PENDING_REVIEW transaction and either complete or flag it."""
        tx = await self._payments.get_by_id_for_update(tx_id)
        if tx is None:
            logger.warning("antifraud_tx_not_found", tx_id=str(tx_id))
            await self._session.rollback()
            return

        if tx.status != TransactionStatus.PENDING_REVIEW:
            # Idempotent skip if already processed.
            await self._session.rollback()
            return

        evaluation = await AntifraudService(self._session, self._redis).evaluate(
            tx_id=tx.id,
            sender_id=tx.sender_id,
            amount=tx.amount,
        )

        if evaluation.risk_score < settings.ANTIFRAUD_RISK_THRESHOLD:
            await self._complete_low_risk_payment(tx_id=tx.id, risk_score=evaluation.risk_score)
            return

        await self._handle_high_risk_payment(
            tx_id=tx.id,
            risk_score=evaluation.risk_score,
            triggered_rules=evaluation.triggered_rules,
        )

    async def _complete_low_risk_payment(self, *, tx_id: uuid.UUID, risk_score: int) -> None:
        tx = await self._payments.get_by_id_for_update(tx_id)
        if tx is None or tx.status != TransactionStatus.PENDING_REVIEW:
            await self._session.rollback()
            return

        users = await self._users.get_many_for_update([tx.sender_id, tx.recipient_id])
        sender = users[tx.sender_id]
        recipient = users[tx.recipient_id]

        sender.held_balance -= tx.amount
        recipient.balance += tx.amount
        tx.status = TransactionStatus.COMPLETED
        tx.risk_score = risk_score

        await self._session.commit()

        alert = {
            "type": "payment.completed",
            "tx_id": str(tx.id),
            "amount": f"{tx.amount:.2f}",
            "currency": tx.currency,
            "recipient_id": str(tx.recipient_id),
            "risk_score": tx.risk_score,
        }
        await self._redis.publish(user_alerts_channel(tx.sender_id), json.dumps(alert))

    async def _handle_high_risk_payment(
        self,
        *,
        tx_id: uuid.UUID,
        risk_score: int,
        triggered_rules: list[str],
    ) -> None:
        tx = await self._payments.get_by_id_for_update(tx_id)
        if tx is None or tx.status != TransactionStatus.PENDING_REVIEW:
            await self._session.rollback()
            return

        verdict = await AIVerdictService(self._redis).generate_verdict(
            amount=tx.amount,
            currency=tx.currency,
            risk_score=risk_score,
            triggered_rules=triggered_rules,
        )
        verdict_dict = verdict.model_dump()

        device = await self._devices.get_latest_active_by_user(tx.sender_id)
        if device is None:
            sender = await self._users.get_for_update(tx.sender_id)
            if sender is not None:
                sender.held_balance -= tx.amount
                sender.balance += tx.amount
            verdict_dict["recommendation"] = (
                "Rejected automatically: no active ECDSA biometric device enrolled."
            )
            tx.status = TransactionStatus.REJECTED
            tx.risk_score = risk_score
            tx.ai_verdict = verdict_dict
            await self._session.commit()

            rejected_alert = {
                "type": "payment.rejected",
                "tx_id": str(tx.id),
                "amount": f"{tx.amount:.2f}",
                "currency": tx.currency,
                "recipient_id": str(tx.recipient_id),
                "risk_score": tx.risk_score,
                "ai_verdict": tx.ai_verdict,
            }
            await self._redis.publish(
                user_alerts_channel(tx.sender_id),
                json.dumps(rejected_alert),
            )
            return

        nonce = secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC).replace(microsecond=0) + timedelta(
            seconds=settings.CHALLENGE_TTL_SECONDS
        )
        canonical_payload = build_canonical_payload(
            tx_id=tx.id,
            amount=tx.amount,
            currency=tx.currency,
            recipient_id=tx.recipient_id,
            nonce=nonce,
            expires_at=expires_at,
        )

        await self._challenges.create(
            transaction_id=tx.id,
            device_id=device.id,
            nonce=nonce,
            canonical_payload=canonical_payload,
            expires_at=expires_at,
        )

        tx.status = TransactionStatus.AWAITING_BIOMETRIC
        tx.risk_score = risk_score
        tx.ai_verdict = verdict_dict

        await self._outbox.create(
            aggregate_id=tx.id,
            event_type=settings.KAFKA_TOPIC_PAYMENTS_FLAGGED,
            payload={
                "transaction_id": str(tx.id),
                "sender_id": str(tx.sender_id),
                "recipient_id": str(tx.recipient_id),
                "amount": f"{tx.amount:.2f}",
                "currency": tx.currency,
                "risk_score": risk_score,
                "ai_verdict": verdict_dict,
                "device_id": device.device_id,
            },
        )
        await self._session.commit()

        challenge_alert = {
            "type": "security.challenge",
            "tx_id": str(tx.id),
            "amount": f"{tx.amount:.2f}",
            "currency": tx.currency,
            "recipient_id": str(tx.recipient_id),
            "risk_score": tx.risk_score,
            "ai_verdict": tx.ai_verdict,
            "device_id": device.device_id,
            "nonce": nonce,
            "canonical_payload": canonical_payload,
            "expires_at": expires_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        await self._redis.publish(
            user_alerts_channel(tx.sender_id),
            json.dumps(challenge_alert),
        )
