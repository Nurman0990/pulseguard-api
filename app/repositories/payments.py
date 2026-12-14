import uuid
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import TransactionStatus
from app.models.transaction import Transaction


class PaymentRepository:
    """Database access for Transaction entities."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tx_id: uuid.UUID) -> Transaction | None:
        """Fetch a transaction by primary key."""
        stmt = select(Transaction).where(Transaction.id == tx_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id_for_update(self, tx_id: uuid.UUID) -> Transaction | None:
        """Fetch and row-lock a transaction by primary key."""
        stmt = (
            select(Transaction)
            .where(Transaction.id == tx_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_avg_completed_amount(self, sender_id: uuid.UUID) -> Decimal | None:
        """Return average amount of past COMPLETED transactions for a sender."""
        stmt = select(func.avg(Transaction.amount)).where(
            Transaction.sender_id == sender_id,
            Transaction.status == TransactionStatus.COMPLETED,
        )
        result = await self._session.execute(stmt)
        avg_val = result.scalar_one_or_none()
        if avg_val is None:
            return None
        return Decimal(str(avg_val))

    async def get_by_idempotency_key(self, idempotency_key: str) -> Transaction | None:
        """Fetch a transaction by its unique idempotency key."""
        stmt = select(Transaction).where(Transaction.idempotency_key == idempotency_key)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        idempotency_key: str,
        sender_id: uuid.UUID,
        recipient_id: uuid.UUID,
        amount: Decimal,
        currency: str,
        status: TransactionStatus = TransactionStatus.PENDING_REVIEW,
    ) -> Transaction:
        """Insert and flush a new payment transaction."""
        tx = Transaction(
            idempotency_key=idempotency_key,
            sender_id=sender_id,
            recipient_id=recipient_id,
            amount=amount,
            currency=currency,
            status=status,
        )
        self._session.add(tx)
        await self._session.flush()
        return tx

    async def list_for_user(
        self,
        *,
        user_id: uuid.UUID,
        status: TransactionStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Transaction], int]:
        """Return paginated incoming/outgoing transactions for a user and total count."""
        participant_filter = or_(
            Transaction.sender_id == user_id,
            Transaction.recipient_id == user_id,
        )
        filters = [participant_filter]
        if status is not None:
            filters.append(Transaction.status == status)

        count_stmt = select(func.count(Transaction.id)).where(*filters)
        total_result = await self._session.execute(count_stmt)
        total = int(total_result.scalar_one())

        items_stmt = (
            select(Transaction)
            .where(*filters)
            .order_by(Transaction.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items_result = await self._session.execute(items_stmt)
        return list(items_result.scalars().all()), total
