import json

import redis as sync_redis
from starlette.testclient import TestClient

from app.core.config import settings
from app.main import create_app


def test_websocket_alerts_streams_redis_pubsub_events() -> None:
    """Connecting to WS /api/v1/ws/alerts receives JSON events published to Redis."""
    app = create_app()
    with TestClient(app) as client:
        reg_resp = client.post(
            "/api/v1/auth/register",
            json={"email": "ws-user@example.com", "password": "StrongPassword123!"},
        )
        assert reg_resp.status_code == 201
        user_id = reg_resp.json()["id"]

        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": "ws-user@example.com", "password": "StrongPassword123!"},
        )
        token = login_resp.json()["access_token"]

        with client.websocket_connect(f"/api/v1/ws/alerts?token={token}") as ws:
            ws.send_text("ping")
            assert ws.receive_text() == "pong"

            pub = sync_redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
            try:
                expected = {
                    "type": "security.challenge",
                    "tx_id": "11111111-1111-1111-1111-111111111111",
                    "amount": "60000.00",
                    "currency": "KZT",
                }
                pub.publish(f"user:{user_id}:alerts", json.dumps(expected))
            finally:
                pub.close()

            received = ws.receive_json()
            assert received == expected
