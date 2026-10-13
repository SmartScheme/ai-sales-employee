import pytest

from app.modules.identity.application.rate_limit import login_limiter
from app.modules.identity.domain.passwords import (
    WeakPasswordError,
    hash_password,
    validate_password,
    verify_password,
)
from tests.helpers import ADMIN, make_tenant

CSRF = {"X-Requested-With": "dashboard"}


def test_password_hashing_roundtrip_and_policy():
    h = hash_password("correct-horse-9")
    assert h.startswith("scrypt$") and verify_password("correct-horse-9", h)
    assert not verify_password("wrong-horse-9", h) and not verify_password("x", "garbage")
    for weak in ("short1", "onlyletterslong", "1234567890123"):
        with pytest.raises(WeakPasswordError):
            validate_password(weak)


@pytest.fixture(autouse=True)
def _reset_limiter():
    login_limiter._events.clear()


async def _user(client, password="Str0ng-pass!"):
    tenant_id, _ = await make_tenant()
    r = await client.post(
        f"/api/v1/admin/tenants/{tenant_id}/users",
        headers=ADMIN,
        json={"email": "Owner@Agency.uz", "role": "owner", "password": password},
    )
    assert r.status_code == 201, r.text
    return tenant_id


async def test_login_session_csrf_and_logout(client):
    await _user(client)
    bad = await client.post(
        "/api/v1/auth/login", json={"email": "owner@agency.uz", "password": "nope"}
    )
    assert bad.status_code == 401
    ok = await client.post(
        "/api/v1/auth/login", json={"email": " OWNER@agency.uz ", "password": "Str0ng-pass!"}
    )
    assert ok.status_code == 200 and "ase_session" in ok.cookies
    set_cookie = ok.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=lax" in set_cookie

    assert (await client.get("/api/v1/me")).status_code == 200  # cookie auth on reads
    no_csrf = await client.post("/api/v1/campaigns", json={"title": "x"})
    assert no_csrf.status_code == 403
    with_csrf = await client.post("/api/v1/campaigns", json={"title": "x"}, headers=CSRF)
    assert with_csrf.status_code == 201

    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    client.cookies.clear()
    assert (await client.get("/api/v1/me")).status_code == 401


async def test_revoked_session_token_is_rejected_even_if_replayed(client):
    await _user(client)
    ok = await client.post(
        "/api/v1/auth/login", json={"email": "owner@agency.uz", "password": "Str0ng-pass!"}
    )
    token = ok.cookies["ase_session"]
    await client.post("/api/v1/auth/logout")
    client.cookies.set("ase_session", token)
    assert (await client.get("/api/v1/me")).status_code == 401


async def test_login_is_rate_limited(client):
    await _user(client)
    codes = [
        (
            await client.post(
                "/api/v1/auth/login", json={"email": "owner@agency.uz", "password": f"bad{i}"}
            )
        ).status_code
        for i in range(10)
    ]
    assert codes[:8] == [401] * 8 and codes[8:] == [429, 429]


async def test_admin_generates_password_and_rejects_duplicates(client):
    tenant_id, _ = await make_tenant()
    r = await client.post(
        f"/api/v1/admin/tenants/{tenant_id}/users", headers=ADMIN, json={"email": "m@agency.uz"}
    )
    assert r.status_code == 201 and len(r.json()["password"]) >= 12
    dup = await client.post(
        f"/api/v1/admin/tenants/{tenant_id}/users", headers=ADMIN, json={"email": "M@agency.uz"}
    )
    assert dup.status_code == 409
    weak = await client.post(
        f"/api/v1/admin/tenants/{tenant_id}/users",
        headers=ADMIN,
        json={"email": "w@agency.uz", "password": "123"},
    )
    assert weak.status_code == 422


async def test_recording_redirect_is_tenant_scoped(client):
    _, key = await make_tenant()
    _, other = await make_tenant()
    call = (
        await client.post(
            "/api/v1/calls/trigger",
            headers={"X-API-Key": key},
            json={"phone_number": "+998901234500"},
        )
    ).json()
    r = await client.get(
        f"/api/v1/calls/{call['call_session_id']}/recording", headers={"X-API-Key": key}
    )
    assert r.status_code == 302 and r.headers["location"].startswith("https://recordings.example/")
    assert r.headers["cache-control"] == "no-store"
    denied = await client.get(
        f"/api/v1/calls/{call['call_session_id']}/recording", headers={"X-API-Key": other}
    )
    assert denied.status_code == 404
