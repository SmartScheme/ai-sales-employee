import pytest

from app.modules.tenant.domain.validation import UnsafeUrlError, validate_outbound_webhook_url
from tests.helpers import ADMIN, SECRET, end_of_call, make_tenant


async def test_contacts_import_dedups_and_reports_invalid(client):
    _, key = await make_tenant()
    h = {"X-API-Key": key}
    r = await client.post(
        "/api/v1/contacts/import",
        headers=h,
        json={
            "contacts": [
                {"phone_number": "+998 90 111 22 33", "first_name": "Ali"},
                {"phone_number": "+998901112233", "first_name": "Ali V."},
                {"phone_number": "12345"},
            ]
        },
    )
    body = r.json()
    assert body["upserted"] == 1 and body["invalid"][0]["index"] == 2
    listing = (await client.get("/api/v1/contacts?search=Ali", headers=h)).json()
    assert listing["total"] == 1 and listing["items"][0]["first_name"] == "Ali V."
    cid = listing["items"][0]["id"]
    patched = await client.patch(f"/api/v1/contacts/{cid}", headers=h, json={"do_not_call": True})
    assert patched.json()["do_not_call"] is True
    created = await client.post(
        "/api/v1/contacts", headers=h, json={"phone_number": "+998901110000"}
    )
    assert created.status_code == 201 and created.json()["phone_number"] == "+998901110000"


async def test_campaign_validation(client):
    _, key = await make_tenant()
    h = {"X-API-Key": key}
    for bad in (
        {"timezone": "Mars/Base"},
        {"max_attempts": 9},
        {"retry_delay_minutes": 1},
        {"call_window_start": "10:00", "call_window_end": "10:00"},
    ):
        r = await client.post("/api/v1/campaigns", headers=h, json={"title": "x", **bad})
        assert r.status_code == 422, bad


async def test_calls_list_and_stats_cover_pilot_metrics(client):
    _, key = await make_tenant()
    h = {"X-API-Key": key}
    ids = []
    for phone in ("+998900000101", "+998900000102", "+998900000103"):
        ids.append(
            (
                await client.post("/api/v1/calls/trigger", headers=h, json={"phone_number": phone})
            ).json()["provider_call_id"]
        )
    hot = {"is_relevant": True, "region": "Юнусабад", "budget": "100k"}
    await client.post("/vapi/webhook", headers=SECRET, json=end_of_call(ids[0], hot))
    await client.post(
        "/vapi/webhook", headers=SECRET, json=end_of_call(ids[1], {"is_relevant": False})
    )
    na = end_of_call(ids[2], {}, reason="customer-did-not-answer")
    na["message"]["artifact"]["messages"] = []
    na["message"]["cost"] = 0.01
    await client.post("/vapi/webhook", headers=SECRET, json=na)

    calls = (await client.get("/api/v1/calls", headers=h)).json()
    assert calls["total"] == 3
    row = next(c for c in calls["items"] if c["lead_status"] == "HOT")
    for field in (
        "phone_number",
        "call_status",
        "is_answered",
        "duration_seconds",
        "lead_status",
        "ai_summary",
        "follow_up_needed",
        "manager_handoff_needed",
    ):
        assert field in row
    assert "transcript" in (await client.get(f"/api/v1/calls/{row['id']}", headers=h)).json()
    hot_only = (await client.get("/api/v1/calls?lead_status=HOT", headers=h)).json()
    assert hot_only["total"] == 1

    s = (await client.get("/api/v1/stats", headers=h)).json()["summary"]
    assert (s["calls_total"], s["answered"], s["hot"], s["not_interested"]) == (3, 2, 1, 1)
    assert s["contact_rate"] == pytest.approx(0.6667, abs=1e-4)
    assert s["hot_ratio"] == 0.5
    assert s["total_cost_usd"] == pytest.approx(0.25)
    assert s["cost_per_hot_usd"] == pytest.approx(0.25)
    me = (await client.get("/api/v1/me", headers=h)).json()
    assert me["telegram_connected"] and me["outbound_ready"]


async def test_admin_onboarding_and_key_rotation(client):
    assert (await client.get("/api/v1/admin/tenants")).status_code == 401
    r = await client.post(
        "/api/v1/admin/tenants",
        headers=ADMIN,
        json={
            "name": "Agency B",
            "slug": "agency-b",
            "vapi_phone_number_id": "pn-b",
            "settings": {"qualification": {"hot_requires_broker_consent": True}},
        },
    )
    assert r.status_code == 201
    tenant, key = r.json()["tenant"], r.json()["api_key"]
    assert (await client.get("/api/v1/me", headers={"X-API-Key": key})).json()["name"] == "Agency B"
    dup = await client.post(
        "/api/v1/admin/tenants", headers=ADMIN, json={"name": "x", "slug": "agency-b"}
    )
    assert dup.status_code == 409
    bad_url = await client.patch(
        f"/api/v1/admin/tenants/{tenant['id']}",
        headers=ADMIN,
        json={"crm_webhook_url": "http://169.254.169.254/latest"},
    )
    assert bad_url.status_code == 422

    new_key = (
        await client.post(f"/api/v1/admin/tenants/{tenant['id']}/api-keys", headers=ADMIN)
    ).json()["api_key"]
    keys = (
        await client.get(f"/api/v1/admin/tenants/{tenant['id']}/api-keys", headers=ADMIN)
    ).json()
    old = next(k for k in keys if k["label"] == "initial")
    await client.delete(f"/api/v1/admin/tenants/{tenant['id']}/api-keys/{old['id']}", headers=ADMIN)
    assert (await client.get("/api/v1/me", headers={"X-API-Key": key})).status_code == 401
    assert (await client.get("/api/v1/me", headers={"X-API-Key": new_key})).status_code == 200


@pytest.mark.parametrize(
    "url",
    [
        "http://crm.example.com/hook",
        "https://localhost/x",
        "https://10.0.0.5/x",
        "https://[::1]/x",
        "ftp://a.b/c",
    ],
)
def test_crm_url_validation_rejects_internal_targets(url):
    with pytest.raises(UnsafeUrlError):
        validate_outbound_webhook_url(url)


def test_crm_url_validation_accepts_public_https():
    assert validate_outbound_webhook_url(" https://crm.example.com/hook ") == (
        "https://crm.example.com/hook"
    )


async def test_dashboard_served_with_security_headers(client):
    root = await client.get("/")
    assert root.status_code == 307 and root.headers["location"] == "/dashboard/"
    page = await client.get("/dashboard/")
    assert page.status_code == 200 and "AI Sales Employee" in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert (await client.get("/dashboard/app.js")).status_code == 200
    assert (await client.get("/health/ready")).json() == {"status": "ready"}


async def test_web_call_config_requires_auth_and_assistant(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "vapi_public_key", "pk-test")
    _, key = await make_tenant(vapi_assistant_id="asst-web")
    assert (await client.get("/api/v1/web-call")).status_code == 401
    r = await client.get("/api/v1/web-call", headers={"X-API-Key": key})
    assert r.json() == {
        "public_key": "pk-test",
        "assistant_id": "asst-web",
        "outbound_assistant_id": "asst-web",
    }
    _, key2 = await make_tenant(vapi_assistant_id=None)
    assert (await client.get("/api/v1/web-call", headers={"X-API-Key": key2})).status_code == 409
