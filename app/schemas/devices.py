import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DeviceEnrollRequest(BaseModel):
    """Request payload for enrolling or re-binding an Android ECDSA device."""

    device_id: str = Field(min_length=1, max_length=255)
    public_key_pem: str = Field(min_length=1)


class DeviceResponse(BaseModel):
    """Paired device representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    device_id: str
    public_key_pem: str
    is_active: bool
    created_at: datetime
    revoked_at: datetime | None
