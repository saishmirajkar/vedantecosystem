"""Authentication: login, refresh rotation, reuse detection, rate limiting, OTP, password reset, CSRF header."""

from app.integrations.notify_channels import MOCK_OUTBOX
from tests.factories import PASSWORD, headers

CSRF = {"X-Requested-With": "above-web"}


def use_refresh(client, token):
    client.cookies.clear()
    client.cookies.set("above_refresh", token)


def login(client, identifier, password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"identifier": identifier, "password": password})


def test_login_and_me(client, world):
    r = login(client, "rita@example.com")
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    assert "above_refresh" in r.cookies
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["full_name"] == "Rita Resident"
    assert "resident" in me["shells"]
    assert [u["unit_number"] for u in me["units"]] == ["A-101"]


def test_login_by_phone_and_bad_password(client, world):
    assert login(client, "+919111111111").status_code == 200
    r = login(client, "rita@example.com", "wrong-password")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthenticated"
    # Unknown users get the same response (no account enumeration).
    r2 = login(client, "nobody@example.com", "wrong-password")
    assert r2.status_code == 401
    assert r2.json()["error"]["message"] == r.json()["error"]["message"]


def test_login_rate_limited(client, world):
    for _ in range(10):
        login(client, "rita@example.com", "wrong-password")
    r = login(client, "rita@example.com")
    assert r.status_code == 429


def test_refresh_rotation_and_reuse_detection(client, world):
    login(client, "rita@example.com")
    first = client.cookies.get("above_refresh")
    # CSRF header required
    assert client.post("/api/v1/auth/refresh").status_code == 403
    r = client.post("/api/v1/auth/refresh", headers=CSRF)
    assert r.status_code == 200, r.text
    second = client.cookies.get("above_refresh")
    assert second and second != first
    # Replaying the old (rotated) token revokes the whole family.
    use_refresh(client, first)
    assert client.post("/api/v1/auth/refresh", headers=CSRF).status_code == 401
    use_refresh(client, second)
    assert client.post("/api/v1/auth/refresh", headers=CSRF).status_code == 401


def test_logout_revokes_refresh(client, world):
    login(client, "rita@example.com")
    token = client.cookies.get("above_refresh")
    assert client.post("/api/v1/auth/logout", headers=CSRF).status_code == 204
    use_refresh(client, token)
    assert client.post("/api/v1/auth/refresh", headers=CSRF).status_code == 401


def test_unauthenticated_and_bad_token(client, world):
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_inactive_user_cannot_use_token(client, db, world):
    world.res_a1.is_active = False
    db.commit()
    assert client.get("/api/v1/auth/me", headers=headers(world.res_a1)).status_code == 401
    assert login(client, "rita@example.com").status_code == 401


def test_otp_login(client, world):
    MOCK_OUTBOX.clear()
    assert client.post("/api/v1/auth/otp/request", json={"phone": "+919111111111"}).status_code == 202
    sms = [m for m in MOCK_OUTBOX if m["to"] == "+919111111111"]
    assert sms, MOCK_OUTBOX
    code = "".join(ch for ch in sms[-1]["body"] if ch.isdigit())[:6]
    assert client.post("/api/v1/auth/otp/verify", json={"phone": "+919111111111", "code": "000000" if code != "000000"
                                                          else "111111"}).status_code == 401
    r = client.post("/api/v1/auth/otp/verify", json={"phone": "+919111111111", "code": code})
    assert r.status_code == 200, r.text


def test_password_reset_flow(client, world):
    MOCK_OUTBOX.clear()
    assert client.post("/api/v1/auth/password/forgot", json={"email": "rita@example.com"}).status_code == 202
    mail = [m for m in MOCK_OUTBOX if m["to"] == "rita@example.com"]
    assert mail
    token = mail[-1]["body"].split("token=")[1].split()[0]
    r = client.post("/api/v1/auth/password/reset", json={"token": token, "new_password": "BrandNewPass99!"})
    assert r.status_code == 204, r.text
    assert login(client, "rita@example.com").status_code == 401
    assert login(client, "rita@example.com", "BrandNewPass99!").status_code == 200
    # token is single-use
    assert client.post("/api/v1/auth/password/reset",
                       json={"token": token, "new_password": "AnotherPass99!"}).status_code in (400, 401, 422)
