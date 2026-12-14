import uuid

from locust import HttpUser, between, task


class PulseGuardUser(HttpUser):
    """Simulates a mobile client interacting with PulseGuard API."""

    wait_time = between(0.2, 0.8)

    def on_start(self) -> None:
        """Register a unique sender and recipient, then log in."""
        suffix = uuid.uuid4().hex[:12]
        self.email = f"load-{suffix}@example.com"
        self.password = "StrongPassword123!"
        self.recipient_email = f"recip-{suffix}@example.com"

        self.client.post(
            "/api/v1/auth/register",
            json={"email": self.recipient_email, "password": self.password},
            name="/api/v1/auth/register",
        )
        self.client.post(
            "/api/v1/auth/register",
            json={"email": self.email, "password": self.password},
            name="/api/v1/auth/register",
        )
        login_resp = self.client.post(
            "/api/v1/auth/login",
            json={"email": self.email, "password": self.password},
            name="/api/v1/auth/login",
        )
        token = login_resp.json().get("access_token", "")
        self.headers = {"Authorization": f"Bearer {token}"}

    @task(3)
    def get_wallet(self) -> None:
        """Fetch authenticated user wallet balances."""
        self.client.get("/api/v1/wallet/me", headers=self.headers, name="/api/v1/wallet/me")

    @task(2)
    def list_payments(self) -> None:
        """Fetch paginated transaction history."""
        self.client.get(
            "/api/v1/payments?limit=20&offset=0",
            headers=self.headers,
            name="/api/v1/payments [GET]",
        )

    @task(1)
    def get_analytics(self) -> None:
        """Fetch 30-day CTE/window function spending analytics."""
        self.client.get(
            "/api/v1/analytics/spending-summary?days=30",
            headers=self.headers,
            name="/api/v1/analytics/spending-summary",
        )

    @task(2)
    def create_idempotent_payment(self) -> None:
        """Create an idempotent payment transfer."""
        headers = {
            **self.headers,
            "Idempotency-Key": f"locust-{uuid.uuid4().hex}",
        }
        self.client.post(
            "/api/v1/payments",
            headers=headers,
            json={
                "recipient_email": self.recipient_email,
                "amount": "10.00",
                "currency": "KZT",
            },
            name="/api/v1/payments [POST]",
        )
