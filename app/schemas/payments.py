import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.models.enums import TransactionStatus


class WalletResponse(BaseModel):
    """Authenticated user's wallet balance summary."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    balance: Decimal
    held_balance: Decimal
    currency: str


class CreatePaymentRequest(BaseModel):
    """Request payload for initiating a payment transfer."""

    recipient_id: uuid.UUID | None = None
    recipient_email: EmailStr | None = None
    amount: Decimal = Field(gt=Decimal("0"), max_digits=18, decimal_places=2)
    currency: str = Field(default="KZT", min_length=3, max_length=3)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        """Normalize currency code to uppercase ISO 4217."""
        normalized = value.strip().upper()
        if len(normalized) != 3 or not normalized.isalpha():
            raise ValueError("Currency must be a 3-letter ISO 4217 code")
        return normalized

    @model_validator(mode="after")
    def validate_recipient_target(self) -> "CreatePaymentRequest":
        """Ensure exactly one of recipient_id or recipient_email is provided."""
        has_id = self.recipient_id is not None
        has_email = self.recipient_email is not None
        if has_id == has_email:
            raise ValueError("Provide exactly one of 'recipient_id' or 'recipient_email'")
        return self


class TransactionResponse(BaseModel):
    """Payment transaction representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    idempotency_key: str
    sender_id: uuid.UUID
    recipient_id: uuid.UUID
    amount: Decimal
    currency: str
    status: TransactionStatus
    risk_score: int | None
    ai_verdict: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class TransactionListResponse(BaseModel):
    """Paginated list of transactions."""

    items: list[TransactionResponse]
    total: int
    limit: int
    offset: int
