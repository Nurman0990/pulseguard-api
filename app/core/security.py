import base64
import binascii
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_pem_public_key,
)

from app.core.config import settings
from app.core.exceptions import UnauthorizedError, ValidationError

_password_hasher = PasswordHasher()


@dataclass(frozen=True)
class TokenPayload:
    """Decoded JWT token claims."""

    sub: uuid.UUID
    jti: str
    token_type: Literal["access", "refresh"]
    exp: int
    iat: int


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2."""
    return _password_hasher.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2 hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except VerifyMismatchError:
        return False


def create_access_token(user_id: uuid.UUID) -> str:
    """Create a short-lived JWT access token."""
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": str(user_id),
        "jti": uuid.uuid4().hex,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(user_id: uuid.UUID) -> tuple[str, str, int]:
    """Create a JWT refresh token and return (token, jti, ttl_seconds)."""
    now = datetime.now(UTC)
    ttl_seconds = settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60
    exp = now + timedelta(seconds=ttl_seconds)
    jti = uuid.uuid4().hex
    payload = {
        "sub": str(user_id),
        "jti": jti,
        "type": "refresh",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token, jti, ttl_seconds


def decode_token(token: str, expected_type: Literal["access", "refresh"]) -> TokenPayload:
    """Decode and validate a JWT token's signature, expiration, and type."""
    try:
        raw = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        token_type = raw.get("type")
        if token_type != expected_type:
            raise UnauthorizedError("Invalid token type")
        return TokenPayload(
            sub=uuid.UUID(str(raw["sub"])),
            jti=str(raw["jti"]),
            token_type=expected_type,
            exp=int(raw["exp"]),
            iat=int(raw["iat"]),
        )
    except UnauthorizedError:
        raise
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise UnauthorizedError("Invalid or expired token") from exc


def validate_ecdsa_p256_public_key(public_key_pem: str) -> str:
    """Validate an X.509 PEM public key on the ECDSA P-256 (SECP256R1) curve."""
    try:
        key = load_pem_public_key(public_key_pem.encode("utf-8"))
    except Exception as exc:
        raise ValidationError("Invalid PEM public key format") from exc

    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValidationError("Public key must be an ECDSA key on curve P-256 (SECP256R1)")

    return key.public_bytes(
        encoding=Encoding.PEM,
        format=PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")


def build_canonical_payload(
    *,
    tx_id: uuid.UUID,
    amount: Decimal,
    currency: str,
    recipient_id: uuid.UUID,
    nonce: str,
    expires_at: datetime,
) -> str:
    """Build the deterministic ECDSA canonical payload string."""
    expires_at_utc_z = expires_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"{tx_id}|{amount:.2f}|{currency}|{recipient_id}|{nonce}|{expires_at_utc_z}"


def verify_ecdsa_p256_signature(
    *,
    public_key_pem: str,
    canonical_payload: str,
    signature_b64: str,
) -> bool:
    """Verify a Base64-encoded ASN.1 DER SHA256withECDSA signature on curve P-256."""
    try:
        signature_bytes = base64.b64decode(signature_b64, validate=True)
        key = load_pem_public_key(public_key_pem.encode("utf-8"))
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(
            key.curve, ec.SECP256R1
        ):
            return False
        key.verify(
            signature_bytes,
            canonical_payload.encode("utf-8"),
            ec.ECDSA(hashes.SHA256()),
        )
        return True
    except (InvalidSignature, ValueError, TypeError, binascii.Error):
        return False
