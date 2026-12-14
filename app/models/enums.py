from enum import StrEnum


class TransactionStatus(StrEnum):
    """Lifecycle states of a payment transaction."""

    PENDING_REVIEW = "PENDING_REVIEW"
    AWAITING_BIOMETRIC = "AWAITING_BIOMETRIC"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class OutboxStatus(StrEnum):
    """Delivery states of a transactional outbox event."""

    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
