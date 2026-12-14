import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class SecurityAlertResponse(BaseModel):
    """Active biometric challenge alert for the paired Android client."""

    tx_id: uuid.UUID
    amount: Decimal
    currency: str
    recipient_id: uuid.UUID
    risk_score: int | None
    ai_verdict: dict[str, Any] | None
    device_id: str
    nonce: str
    canonical_payload: str
    expires_at: datetime


class ConfirmPaymentRequest(BaseModel):
    """ECDSA signature payload submitted by Android client to confirm a flagged payment."""

    device_id: str = Field(min_length=1, max_length=255)
    nonce: str = Field(min_length=1, max_length=128)
    signature_b64: str = Field(min_length=1)
