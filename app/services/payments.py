import asyncio
import uuid
from decimal import Decimal

from redis.asyncio import Redis
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.models.enums import TransactionStatus
from app.models.transaction import Transaction
from app.models.user import User
from app.repositories.outbox import OutboxRepository
from app.repositories.payments import PaymentRepository
from app.repositories.users import UserRepository

_IDEMPOTENCY_LOCK_PREFIX = "payments:idempotency_lock:"
_IDEMPOTENCY_LOCK_TTL_SECONDS = 10
_IDEMPOTENCY_WAIT_RETRIES = 20
_IDEMPOTENCY_WAIT_DELAY_SECONDS = 0.05


class PaymentService:
    """Business logic for payment creation, idempotency, and balance reservation."""

    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self._session = session
        self._redis = redis
        self._users = UserRepository(session)
        self._payments = PaymentRepository(session)
        self._outbox = OutboxRepository(session)

    async def create_payment(
        self,
        *,
        sender_id: uuid.UUID,
        idempotency_key: str,
        recipient_id: uuid.UUID | None,
        recipient_email: str | None,
        amount: Decimal,
        currency: str,
    ) -> Transaction:
        """Create a payment atomically with balance reservation and outbox event."""
        normalized_amount = amount.quantize(Decimal("0.01"))
        normalized_currency = currency.strip().upper()
        if normalized_amount <= Decimal("0.00"):
            raise ValidationError("Payment amount must be positive")

        recipient = await self._resolve_recipient(
            recipient_id=recipient_id,
            recipient_email=recipient_email,
        )
        if recipient.id == sender_id:
            raise ValidationError("Cannot transfer funds to yourself")

        # Fast-path idempotency check before acquiring a lock.
        existing = await self._payments.get_by_idempotency_key(idempotency_key)
        if existing is not None:
            return self._verify_idempotent_match(
                existing=existing,
                sender_id=sender_id,
                recipient_id=recipient.id,
                amount=normalized_amount,
                currency=normalized_currency,
            )

        lock_key = f"{_IDEMPOTENCY_LOCK_PREFIX}{idempotency_key}"
        acquired = await self._redis.set(
            lock_key,
            str(sender_id),
            nx=True,
            ex=_IDEMPOTENCY_LOCK_TTL_SECONDS,
        )

        if not acquired:
            # Another request with the same Idempotency-Key is in flight; wait briefly for commit.
            for _ in range(_IDEMPOTENCY_WAIT_RETRIES):
                await asyncio.sleep(_IDEMPOTENCY_WAIT_DELAY_SECONDS)
                existing = await self._payments.get_by_idempotency_key(idempotency_key)
                if existing is not None:
                    return self._verify_idempotent_match(
                        existing=existing,
                        sender_id=sender_id,
                        recipient_id=recipient.id,
                        amount=normalized_amount,
                        currency=normalized_currency,
                    )

        try:
            return await self._execute_payment_tx(
                sender_id=sender_id,
                recipient=recipient,
                idempotency_key=idempotency_key,
                amount=normalized_amount,
                currency=normalized_currency,
            )
        except IntegrityError as exc:
            await self._session.rollback()
            existing = await self._payments.get_by_idempotency_key(idempotency_key)
            if existing is not None:
                return self._verify_idempotent_match(
                    existing=existing,
                    sender_id=sender_id,
                    recipient_id=recipient.id,
                    amount=normalized_amount,
                    currency=normalized_currency,
                )
            raise ConflictError("Duplicate idempotency key conflict") from exc
        finally:
            if acquired:
                await self._redis.delete(lock_key)

    async def list_payments(
        self,
        *,
        user_id: uuid.UUID,
        status: TransactionStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Transaction], int]:
        """List incoming and outgoing transactions for the user."""
        return await self._payments.list_for_user(
            user_id=user_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def get_payment(
        self,
        *,
        user_id: uuid.UUID,
        tx_id: uuid.UUID,
    ) -> Transaction:
        """Fetch a transaction by ID, enforcing participant-only access."""
        tx = await self._payments.get_by_id(tx_id)
        if tx is None:
            raise NotFoundError("Transaction not found")
        if tx.sender_id != user_id and tx.recipient_id != user_id:
            raise ForbiddenError("You do not have access to this transaction")
        return tx

    async def _resolve_recipient(
        self,
        *,
        recipient_id: uuid.UUID | None,
        recipient_email: str | None,
    ) -> User:
        if recipient_id is not None:
            recipient = await self._users.get_by_id(recipient_id)
        elif recipient_email is not None:
            recipient = await self._users.get_by_email(recipient_email.strip().lower())
        else:
            raise ValidationError("Recipient identifier is required")

        if recipient is None:
            raise NotFoundError("Recipient user not found")
        return recipient

    async def _execute_payment_tx(
        self,
        *,
        sender_id: uuid.UUID,
        recipient: User,
        idempotency_key: str,
        amount: Decimal,
        currency: str,
    ) -> Transaction:
        # Row-level FOR UPDATE lock serializes concurrent debits for the same sender.
        sender = await self._users.get_for_update(sender_id)
        if sender is None:
            raise NotFoundError("Sender user not found")

        if sender.currency != currency:
            raise ValidationError(
                f"Currency mismatch: wallet currency is {sender.currency}",
            )

        if sender.balance < amount:
            raise ValidationError(
                "Insufficient balance",
                error_code="insufficient_funds",
            )

        sender.balance -= amount
        sender.held_balance += amount

        tx = await self._payments.create(
            idempotency_key=idempotency_key,
            sender_id=sender.id,
            recipient_id=recipient.id,
            amount=amount,
            currency=currency,
            status=TransactionStatus.PENDING_REVIEW,
        )

        await self._outbox.create(
            aggregate_id=tx.id,
            event_type="payments.created",
            payload={
                "transaction_id": str(tx.id),
                "sender_id": str(sender.id),
                "recipient_id": str(recipient.id),
                "amount": f"{amount:.2f}",
                "currency": currency,
                "status": tx.status.value,
                "created_at": tx.created_at.isoformat(),
            },
        )

        await self._session.commit()
        return tx

    @staticmethod
    def _verify_idempotent_match(
        *,
        existing: Transaction,
        sender_id: uuid.UUID,
        recipient_id: uuid.UUID,
        amount: Decimal,
        currency: str,
    ) -> Transaction:
        if (
            existing.sender_id != sender_id
            or existing.recipient_id != recipient_id
            or existing.amount != amount
            or existing.currency != currency
        ):
            raise ConflictError(
                "Idempotency-Key was already used with different payment parameters",
            )
        return existing
