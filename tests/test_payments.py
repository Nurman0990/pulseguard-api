import asyncio
import uuid
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.database import async_session_factory
from app.models.enums import OutboxStatus, TransactionStatus
from app.models.outbox import OutboxEvent
from app.models.transaction import Transaction
from app.models.user import User


async def _register_and_login(api_client: AsyncClient, email: str) -> tuple[uuid.UUID, str]:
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


async def test_create_payment_reserves_balance_and_writes_outbox(
    api_client: AsyncClient,
) -> None:
    """Creating a payment moves funds to held_balance, creates tx and outbox_events."""
    sender_id, sender_token = await _register_and_login(api_client, "sender@example.com")
    recipient_id, _ = await _register_and_login(api_client, "recipient@example.com")

    resp = await api_client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {sender_token}",
            "Idempotency-Key": "pay-001",
        },
        json={
            "recipient_id": str(recipient_id),
            "amount": "15000.00",
            "currency": "KZT",
        },
    )
    assert resp.status_code == 201
    tx_data = resp.json()
    assert tx_data["status"] == TransactionStatus.PENDING_REVIEW.value
    assert tx_data["amount"] == "15000.00"
    assert tx_data["sender_id"] == str(sender_id)
    assert tx_data["recipient_id"] == str(recipient_id)

    wallet_resp = await api_client.get(
        "/api/v1/wallet/me",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert wallet_resp.json()["balance"] == "85000.00"
    assert wallet_resp.json()["held_balance"] == "15000.00"

    # Verify outbox event was persisted atomically
    async with async_session_factory() as session:
        events = (
            (
                await session.execute(
                    select(OutboxEvent).where(OutboxEvent.aggregate_id == uuid.UUID(tx_data["id"]))
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1
        assert events[0].event_type == "payments.created"
        assert events[0].status == OutboxStatus.PENDING
        assert events[0].payload["amount"] == "15000.00"

    # Verify list & detail endpoints
    list_resp = await api_client.get(
        "/api/v1/payments",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    detail_resp = await api_client.get(
        f"/api/v1/payments/{tx_data['id']}",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert detail_resp.status_code == 200
    assert detail_resp.json()["id"] == tx_data["id"]


async def test_payment_idempotency_concurrent_requests(api_client: AsyncClient) -> None:
    """5 concurrent requests with the same Idempotency-Key create exactly 1 transaction."""
    sender_id, sender_token = await _register_and_login(api_client, "idemp-sender@example.com")
    recipient_id, _ = await _register_and_login(api_client, "idemp-recip@example.com")

    async def send_once() -> int:
        r = await api_client.post(
            "/api/v1/payments",
            headers={
                "Authorization": f"Bearer {sender_token}",
                "Idempotency-Key": "same-key-123",
            },
            json={
                "recipient_id": str(recipient_id),
                "amount": "12000.00",
                "currency": "KZT",
            },
        )
        return r.status_code

    statuses = await asyncio.gather(*(send_once() for _ in range(5)))
    assert all(code == 201 for code in statuses)

    wallet_resp = await api_client.get(
        "/api/v1/wallet/me",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert wallet_resp.json()["balance"] == "88000.00"
    assert wallet_resp.json()["held_balance"] == "12000.00"

    async with async_session_factory() as session:
        tx_count = (
            (await session.execute(select(Transaction).where(Transaction.sender_id == sender_id)))
            .scalars()
            .all()
        )
        assert len(tx_count) == 1

    # Same key with different amount must return 409 Conflict
    conflict_resp = await api_client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {sender_token}",
            "Idempotency-Key": "same-key-123",
        },
        json={
            "recipient_id": str(recipient_id),
            "amount": "9999.00",
            "currency": "KZT",
        },
    )
    assert conflict_resp.status_code == 409


async def test_payment_race_condition_prevents_negative_balance(
    api_client: AsyncClient,
) -> None:
    """Two concurrent 8000 KZT payments on a 10000 KZT balance allow only one to succeed."""
    sender_id, sender_token = await _register_and_login(api_client, "race-sender@example.com")
    recipient_id, _ = await _register_and_login(api_client, "race-recip@example.com")

    # Set sender balance to exactly 10000.00 KZT
    async with async_session_factory() as session:
        await session.execute(
            update(User).where(User.id == sender_id).values(balance=Decimal("10000.00"))
        )
        await session.commit()

    async def send_8000(key: str) -> int:
        r = await api_client.post(
            "/api/v1/payments",
            headers={
                "Authorization": f"Bearer {sender_token}",
                "Idempotency-Key": key,
            },
            json={
                "recipient_id": str(recipient_id),
                "amount": "8000.00",
                "currency": "KZT",
            },
        )
        return r.status_code

    results = await asyncio.gather(send_8000("race-key-1"), send_8000("race-key-2"))
    assert sorted(results) == [201, 422]

    wallet_resp = await api_client.get(
        "/api/v1/wallet/me",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert wallet_resp.json()["balance"] == "2000.00"
    assert wallet_resp.json()["held_balance"] == "8000.00"
