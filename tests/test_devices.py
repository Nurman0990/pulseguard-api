from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from httpx import AsyncClient


def _generate_ec_pem(curve: ec.EllipticCurve) -> str:
    private_key = ec.generate_private_key(curve)
    return (
        private_key.public_key()
        .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
    )


def _generate_rsa_pem() -> str:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return (
        private_key.public_key()
        .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
    )


async def _register_and_login(api_client: AsyncClient, email: str) -> str:
    await api_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!"},
    )
    login_resp = await api_client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword123!"},
    )
    return str(login_resp.json()["access_token"])


async def test_enroll_list_rebind_and_revoke_ecdsa_p256_device(
    api_client: AsyncClient,
) -> None:
    """Valid ECDSA P-256 key enrolls, lists, rebinds, and revokes cleanly."""
    token = await _register_and_login(api_client, "device-user@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    pem_1 = _generate_ec_pem(ec.SECP256R1())

    enroll_resp = await api_client.post(
        "/api/v1/devices/enroll",
        headers=headers,
        json={"device_id": "pixel-9-pro-001", "public_key_pem": pem_1},
    )
    assert enroll_resp.status_code == 200
    assert enroll_resp.json()["device_id"] == "pixel-9-pro-001"
    assert enroll_resp.json()["is_active"] is True
    assert enroll_resp.json()["revoked_at"] is None

    list_resp = await api_client.get("/api/v1/devices", headers=headers)
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    # Revoke device
    del_resp = await api_client.delete("/api/v1/devices/pixel-9-pro-001", headers=headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["is_active"] is False
    assert del_resp.json()["revoked_at"] is not None

    # Re-bind same device_id with a new P-256 key
    pem_2 = _generate_ec_pem(ec.SECP256R1())
    rebind_resp = await api_client.post(
        "/api/v1/devices/enroll",
        headers=headers,
        json={"device_id": "pixel-9-pro-001", "public_key_pem": pem_2},
    )
    assert rebind_resp.status_code == 200
    assert rebind_resp.json()["is_active"] is True
    assert rebind_resp.json()["revoked_at"] is None


async def test_enroll_rejects_rsa_wrong_curve_and_garbage_keys(
    api_client: AsyncClient,
) -> None:
    """Non-P256, RSA, and malformed PEM keys are rejected with 422."""
    token = await _register_and_login(api_client, "badkey-user@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    for idx, bad_pem in enumerate(
        [
            _generate_rsa_pem(),
            _generate_ec_pem(ec.SECP384R1()),
            "not-a-pem-key",
        ]
    ):
        resp = await api_client.post(
            "/api/v1/devices/enroll",
            headers=headers,
            json={"device_id": f"bad-device-{idx}", "public_key_pem": bad_pem},
        )
        assert resp.status_code == 422
