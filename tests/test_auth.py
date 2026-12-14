from httpx import AsyncClient


async def test_register_login_and_protected_wallet(api_client: AsyncClient) -> None:
    """User can register, log in, and access protected wallet endpoint."""
    reg_resp = await api_client.post(
        "/api/v1/auth/register",
        json={"email": "alice@example.com", "password": "StrongPassword123!"},
    )
    assert reg_resp.status_code == 201
    reg_data = reg_resp.json()
    assert reg_data["email"] == "alice@example.com"
    assert reg_data["balance"] == "100000.00"
    assert reg_data["held_balance"] == "0.00"
    assert reg_data["currency"] == "KZT"

    login_resp = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200
    tokens = login_resp.json()
    assert "access_token" in tokens
    assert "refresh_token" in tokens

    wallet_resp = await api_client.get(
        "/api/v1/wallet/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert wallet_resp.status_code == 200
    assert wallet_resp.json()["email"] == "alice@example.com"


async def test_protected_endpoint_rejects_missing_token(api_client: AsyncClient) -> None:
    """Protected route returns 401 when Authorization header is missing."""
    resp = await api_client.get("/api/v1/wallet/me")
    assert resp.status_code == 401


async def test_refresh_token_rotation_and_replay_rejection(api_client: AsyncClient) -> None:
    """Refresh rotates tokens once and rejects any reuse of the old refresh token."""
    await api_client.post(
        "/api/v1/auth/register",
        json={"email": "bob@example.com", "password": "StrongPassword123!"},
    )
    login_resp = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "bob@example.com", "password": "StrongPassword123!"},
    )
    old_refresh = login_resp.json()["refresh_token"]

    refresh_resp = await api_client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert refresh_resp.status_code == 200
    new_tokens = refresh_resp.json()
    assert new_tokens["refresh_token"] != old_refresh

    # Reusing the old refresh token must fail.
    replay_resp = await api_client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert replay_resp.status_code == 401

    # Logout revokes the active refresh token.
    logout_resp = await api_client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": new_tokens["refresh_token"]},
    )
    assert logout_resp.status_code == 204

    after_logout = await api_client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": new_tokens["refresh_token"]},
    )
    assert after_logout.status_code == 401
