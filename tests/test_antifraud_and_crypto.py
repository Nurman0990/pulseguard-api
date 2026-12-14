import base64
import json
import uuid
from datetime import UTC, datetime, timedelta

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from httpx import AsyncClient
from sqlalchemy import update

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.redis import get_redis
from app.models.enums import TransactionStatus
from app.models.security_challenge import SecurityChallenge
from app.workers.antifraud_consumer import handle_record
from app.workers.outbox_publisher import process_once


def _generate_p256_keypair() -> tuple[ec.EllipticCurvePrivateKey, str]:
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_pem = (
        private_key.public_key()
        .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
    )
    return private_key, public_pem


def _sign_canonical_payload(private_key: ec.EllipticCurvePrivateKey, payload: str) -> str:
    signature_der = private_key.sign(
        payload.encode("utf-8"),
        ec.ECDSA(hashes.SHA256()),
    )
    return base64.b64encode(signature_der).decode("ascii")


async def _register_and_login(
    api_client: AsyncClient,
    email: str,
) -> tuple[uuid.UUID, str]:
    reg_resp = await api_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!"},
    )
    user_id = uuid.UUID(reg_resp.json()["id"])
    login_resp = await api_client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword123!"},
    )
    return user_id, str(login_resp.json()["access_token"])


async def _enroll_device(
    api_client: AsyncClient,
    token: str,
    device_id: str,
    public_pem: str,
) -> None:
    resp = await api_client.post(
        "/api/v1/devices/enroll",
        headers={"Authorization": f"Bearer {token}"},
        json={"device_id": device_id, "public_key_pem": public_pem},
    )
    assert resp.status_code == 200


async def _drain_topic_from_end(topic: str) -> AIOKafkaConsumer:
    consumer = AIOKafkaConsumer(
        topic,
        bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
        group_id=f"test-group-{uuid.uuid4().hex}",
        auto_offset_reset="latest",
        enable_auto_commit=False,
    )
    await consumer.start()
    await consumer.seek_to_end()
    return consumer


async def _run_outbox_and_antifraud_for_tx(tx_id: str) -> None:
    redis = get_redis()
    consumer = await _drain_topic_from_end(settings.KAFKA_TOPIC_PAYMENTS_CREATED)
    producer = AIOKafkaProducer(bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS)
    await producer.start()
    try:
        published = await process_once(producer)
        assert published >= 1

        deadline = datetime.now(UTC) + timedelta(seconds=10)
        while datetime.now(UTC) < deadline:
            records_map = await consumer.getmany(timeout_ms=500)
            for records in records_map.values():
                for record in records:
                    await handle_record(record, redis=redis, dlq_producer=producer)
                    if record.value and tx_id in record.value.decode("utf-8", errors="ignore"):
                        return
        raise AssertionError(f"Timed out waiting for tx_id={tx_id} on Kafka")
    finally:
        await producer.stop()
        await consumer.stop()


async def test_low_risk_payment_completes_end_to_end(api_client: AsyncClient) -> None:
    """Small payment flows Outbox -> Kafka -> Antifraud -> COMPLETED."""
    _, sender_token = await _register_and_login(api_client, "lowrisk-sender@example.com")
    recipient_id, recip_token = await _register_and_login(api_client, "lowrisk-recip@example.com")

    create_resp = await api_client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {sender_token}",
            "Idempotency-Key": f"low-{uuid.uuid4().hex}",
        },
        json={"recipient_id": str(recipient_id), "amount": "5000.00", "currency": "KZT"},
    )
    assert create_resp.status_code == 201
    tx_id = create_resp.json()["id"]

    await _run_outbox_and_antifraud_for_tx(tx_id)

    tx_resp = await api_client.get(
        f"/api/v1/payments/{tx_id}",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert tx_resp.status_code == 200
    assert tx_resp.json()["status"] == TransactionStatus.COMPLETED.value
    assert tx_resp.json()["risk_score"] == 0

    sender_wallet = await api_client.get(
        "/api/v1/wallet/me",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert sender_wallet.json()["balance"] == "95000.00"
    assert sender_wallet.json()["held_balance"] == "0.00"

    recip_wallet = await api_client.get(
        "/api/v1/wallet/me",
        headers={"Authorization": f"Bearer {recip_token}"},
    )
    assert recip_wallet.json()["balance"] == "105000.00"


async def test_high_risk_payment_ecdsa_confirm_and_replay_protection(
    api_client: AsyncClient,
) -> None:
    """Large payment triggers AWAITING_BIOMETRIC, verifies ECDSA P-256, and blocks replay."""
    _, sender_token = await _register_and_login(api_client, "highrisk-sender@example.com")
    recipient_id, recip_token = await _register_and_login(api_client, "highrisk-recip@example.com")
    private_key, public_pem = _generate_p256_keypair()
    await _enroll_device(api_client, sender_token, "android-pixel-9", public_pem)

    # Establish a small baseline completed payment so 60000.00 triggers LARGE_AMOUNT + ANOMALY.
    baseline_resp = await api_client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {sender_token}",
            "Idempotency-Key": f"base-{uuid.uuid4().hex}",
        },
        json={"recipient_id": str(recipient_id), "amount": "100.00", "currency": "KZT"},
    )
    assert baseline_resp.status_code == 201
    await _run_outbox_and_antifraud_for_tx(baseline_resp.json()["id"])

    create_resp = await api_client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {sender_token}",
            "Idempotency-Key": f"high-{uuid.uuid4().hex}",
        },
        json={"recipient_id": str(recipient_id), "amount": "60000.00", "currency": "KZT"},
    )
    assert create_resp.status_code == 201
    tx_id = create_resp.json()["id"]

    await _run_outbox_and_antifraud_for_tx(tx_id)

    alerts_resp = await api_client.get(
        "/api/v1/security/alerts",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert alerts_resp.status_code == 200
    alerts = alerts_resp.json()
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["tx_id"] == tx_id
    assert alert["device_id"] == "android-pixel-9"
    assert alert["ai_verdict"]["source"] == "fallback"

    # Bad signature -> 403 Forbidden
    other_priv, _ = _generate_p256_keypair()
    bad_sig = _sign_canonical_payload(other_priv, alert["canonical_payload"])
    bad_confirm = await api_client.post(
        f"/api/v1/payments/{tx_id}/confirm",
        headers={"Authorization": f"Bearer {sender_token}"},
        json={
            "device_id": "android-pixel-9",
            "nonce": alert["nonce"],
            "signature_b64": bad_sig,
        },
    )
    assert bad_confirm.status_code == 403

    # Valid ECDSA P-256 signature -> 200 OK & COMPLETED
    valid_sig = _sign_canonical_payload(private_key, alert["canonical_payload"])
    confirm_resp = await api_client.post(
        f"/api/v1/payments/{tx_id}/confirm",
        headers={"Authorization": f"Bearer {sender_token}"},
        json={
            "device_id": "android-pixel-9",
            "nonce": alert["nonce"],
            "signature_b64": valid_sig,
        },
    )
    assert confirm_resp.status_code == 200
    assert confirm_resp.json()["status"] == TransactionStatus.COMPLETED.value

    recip_wallet = await api_client.get(
        "/api/v1/wallet/me",
        headers={"Authorization": f"Bearer {recip_token}"},
    )
    assert recip_wallet.json()["balance"] == "160100.00"

    # Replay Attack -> 409 Conflict
    replay_resp = await api_client.post(
        f"/api/v1/payments/{tx_id}/confirm",
        headers={"Authorization": f"Bearer {sender_token}"},
        json={
            "device_id": "android-pixel-9",
            "nonce": alert["nonce"],
            "signature_b64": valid_sig,
        },
    )
    assert replay_resp.status_code == 409


async def test_velocity_and_anomaly_triggers_biometric_and_reject_restores_balance(
    api_client: AsyncClient,
) -> None:
    """4th rapid anomalous transfer flags for biometric; POST /reject restores balance."""
    _, sender_token = await _register_and_login(api_client, "vel-sender@example.com")
    recipient_id, _ = await _register_and_login(api_client, "vel-recip@example.com")
    _, public_pem = _generate_p256_keypair()
    await _enroll_device(api_client, sender_token, "android-vel-1", public_pem)

    # 3 small completed payments of 100.00 KZT
    for i in range(3):
        r = await api_client.post(
            "/api/v1/payments",
            headers={
                "Authorization": f"Bearer {sender_token}",
                "Idempotency-Key": f"vel-small-{i}-{uuid.uuid4().hex}",
            },
            json={"recipient_id": str(recipient_id), "amount": "100.00", "currency": "KZT"},
        )
        assert r.status_code == 201
        await _run_outbox_and_antifraud_for_tx(r.json()["id"])

    # 4th transfer within 60s with 500.00 KZT (> 3 * 100.00) -> VELOCITY_SPIKE + AMOUNT_ANOMALY
    flagged_resp = await api_client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {sender_token}",
            "Idempotency-Key": f"vel-spike-{uuid.uuid4().hex}",
        },
        json={"recipient_id": str(recipient_id), "amount": "500.00", "currency": "KZT"},
    )
    assert flagged_resp.status_code == 201
    flagged_tx_id = flagged_resp.json()["id"]
    await _run_outbox_and_antifraud_for_tx(flagged_tx_id)

    tx_resp = await api_client.get(
        f"/api/v1/payments/{flagged_tx_id}",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert tx_resp.json()["status"] == TransactionStatus.AWAITING_BIOMETRIC.value
    assert "VELOCITY_SPIKE" in tx_resp.json()["ai_verdict"]["triggered_rules"]

    # Reject payment -> held_balance returns to balance
    reject_resp = await api_client.post(
        f"/api/v1/payments/{flagged_tx_id}/reject",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert reject_resp.status_code == 200
    assert reject_resp.json()["status"] == TransactionStatus.REJECTED.value

    wallet_resp = await api_client.get(
        "/api/v1/wallet/me",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert wallet_resp.json()["balance"] == "99700.00"
    assert wallet_resp.json()["held_balance"] == "0.00"


async def test_expired_challenge_returns_410_gone(api_client: AsyncClient) -> None:
    """Submitting a signature for an expired challenge returns 410 Gone."""
    _, sender_token = await _register_and_login(api_client, "exp-sender@example.com")
    recipient_id, _ = await _register_and_login(api_client, "exp-recip@example.com")
    private_key, public_pem = _generate_p256_keypair()
    await _enroll_device(api_client, sender_token, "android-exp-1", public_pem)

    baseline_resp = await api_client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {sender_token}",
            "Idempotency-Key": f"exp-base-{uuid.uuid4().hex}",
        },
        json={"recipient_id": str(recipient_id), "amount": "100.00", "currency": "KZT"},
    )
    assert baseline_resp.status_code == 201
    await _run_outbox_and_antifraud_for_tx(baseline_resp.json()["id"])

    create_resp = await api_client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {sender_token}",
            "Idempotency-Key": f"exp-{uuid.uuid4().hex}",
        },
        json={"recipient_id": str(recipient_id), "amount": "60000.00", "currency": "KZT"},
    )
    tx_id = create_resp.json()["id"]
    await _run_outbox_and_antifraud_for_tx(tx_id)

    alerts = (
        await api_client.get(
            "/api/v1/security/alerts",
            headers={"Authorization": f"Bearer {sender_token}"},
        )
    ).json()
    alert = alerts[0]
    sig = _sign_canonical_payload(private_key, alert["canonical_payload"])

    # Force expiration in DB
    async with async_session_factory() as session:
        await session.execute(
            update(SecurityChallenge)
            .where(SecurityChallenge.transaction_id == uuid.UUID(tx_id))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=5))
        )
        await session.commit()

    confirm_resp = await api_client.post(
        f"/api/v1/payments/{tx_id}/confirm",
        headers={"Authorization": f"Bearer {sender_token}"},
        json={
            "device_id": "android-exp-1",
            "nonce": alert["nonce"],
            "signature_b64": sig,
        },
    )
    assert confirm_resp.status_code == 410


async def test_poison_message_routed_to_dlq(api_client: AsyncClient) -> None:
    """Malformed JSON in payments.created is sent to payments.dlq without crashing."""
    redis = get_redis()
    dlq_consumer = await _drain_topic_from_end(settings.KAFKA_TOPIC_PAYMENTS_DLQ)
    created_consumer = await _drain_topic_from_end(settings.KAFKA_TOPIC_PAYMENTS_CREATED)
    producer = AIOKafkaProducer(bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS)
    await producer.start()
    try:
        await producer.send_and_wait(
            settings.KAFKA_TOPIC_PAYMENTS_CREATED,
            value=b"{corrupted-json-payload",
        )

        # Consume poisoned record and run handle_record
        deadline = datetime.now(UTC) + timedelta(seconds=10)
        handled = False
        while datetime.now(UTC) < deadline and not handled:
            records_map = await created_consumer.getmany(timeout_ms=500)
            for records in records_map.values():
                for record in records:
                    await handle_record(record, redis=redis, dlq_producer=producer)
                    if record.value == b"{corrupted-json-payload":
                        handled = True
        assert handled

        # Verify DLQ received the error wrapper
        dlq_found = False
        while datetime.now(UTC) < deadline and not dlq_found:
            dlq_map = await dlq_consumer.getmany(timeout_ms=500)
            for records in dlq_map.values():
                for record in records:
                    if record.value:
                        data = json.loads(record.value.decode("utf-8"))
                        if data.get("original_payload") == "{corrupted-json-payload":
                            assert "error" in data
                            assert "timestamp" in data
                            dlq_found = True
        assert dlq_found
    finally:
        await producer.stop()
        await created_consumer.stop()
        await dlq_consumer.stop()
