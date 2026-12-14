import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from httpx import AsyncClient

from app.core.database import async_session_factory
from app.models.enums import TransactionStatus
from app.models.transaction import Transaction


async def _register_and_login(api_client: AsyncClient, email: str) -> tuple[uuid.UUID, str]:
    reg = await api_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!"},
    )
    login = await api_client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword123!"},
    )
    return uuid.UUID(reg.json()["id"]), str(login.json()["access_token"])


async def test_spending_summary_window_functions_and_top_recipients(
    api_client: AsyncClient,
) -> None:
    """Verify CTE daily aggregation, 7-day moving avg, LAG delta, and DENSE_RANK top-5."""
    sender_id, sender_token = await _register_and_login(api_client, "analytics-sender@example.com")
    recip_1, _ = await _register_and_login(api_client, "analytics-r1@example.com")
    recip_2, _ = await _register_and_login(api_client, "analytics-r2@example.com")

    now = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    day_minus_2 = now - timedelta(days=2)
    day_minus_1 = now - timedelta(days=1)

    async with async_session_factory() as session:
        session.add_all(
            [
                # Day -2: 100.00 to recip_1
                Transaction(
                    idempotency_key=f"a-{uuid.uuid4().hex}",
                    sender_id=sender_id,
                    recipient_id=recip_1,
                    amount=Decimal("100.00"),
                    currency="KZT",
                    status=TransactionStatus.COMPLETED,
                    created_at=day_minus_2,
                    updated_at=day_minus_2,
                ),
                # Day -1: 300.00 to recip_2
                Transaction(
                    idempotency_key=f"a-{uuid.uuid4().hex}",
                    sender_id=sender_id,
                    recipient_id=recip_2,
                    amount=Decimal("300.00"),
                    currency="KZT",
                    status=TransactionStatus.COMPLETED,
                    created_at=day_minus_1,
                    updated_at=day_minus_1,
                ),
                # Day 0 (today): 200.00 to recip_1
                Transaction(
                    idempotency_key=f"a-{uuid.uuid4().hex}",
                    sender_id=sender_id,
                    recipient_id=recip_1,
                    amount=Decimal("200.00"),
                    currency="KZT",
                    status=TransactionStatus.COMPLETED,
                    created_at=now,
                    updated_at=now,
                ),
                # Ignored REJECTED transaction
                Transaction(
                    idempotency_key=f"a-{uuid.uuid4().hex}",
                    sender_id=sender_id,
                    recipient_id=recip_1,
                    amount=Decimal("9999.00"),
                    currency="KZT",
                    status=TransactionStatus.REJECTED,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        await session.commit()

    resp = await api_client.get(
        "/api/v1/analytics/spending-summary?days=30",
        headers={"Authorization": f"Bearer {sender_token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["days"] == 30

    series = data["daily_series"]
    assert len(series) == 3

    # Day -2: total=100, moving_avg=100, delta=None
    assert series[0]["daily_total"] == "100.00"
    assert series[0]["moving_avg_7d"] == "100.00"
    assert series[0]["delta_from_prev_day"] is None

    # Day -1: total=300, moving_avg=(100+300)/2=200, delta=+200
    assert series[1]["daily_total"] == "300.00"
    assert series[1]["moving_avg_7d"] == "200.00"
    assert series[1]["delta_from_prev_day"] == "200.00"

    # Day 0: total=200, moving_avg=(100+300+200)/3=200, delta=-100
    assert series[2]["daily_total"] == "200.00"
    assert series[2]["moving_avg_7d"] == "200.00"
    assert series[2]["delta_from_prev_day"] == "-100.00"

    # Top recipients: recip_1 (100+200=300) and recip_2 (300) tie for rank 1 via DENSE_RANK
    top = data["top_recipients"]
    assert len(top) == 2
    assert all(item["total_sent"] == "300.00" for item in top)
    assert all(item["rank"] == 1 for item in top)
