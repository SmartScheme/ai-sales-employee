import hashlib
import hmac
import json

import httpx
from sqlalchemy import select

from app.core.database import SessionFactory
from app.main import app
from app.modules.notification.application.dispatcher import OutboxDispatcher
from app.modules.notification.infrastructure.crm_webhook import CrmWebhookClient
from app.modules.notification.infrastructure.models import OutboxEventModel
from tests.helpers import ADMIN, SECRET, FakeRecordings, FakeTelegram, end_of_call, make_tenant

CRM_URL = "https://crm.example.com/hook"
HOT = {"is_relevant": True, "region": "Юнусабад", "budget": "100k", "investment_intent": "OWN_USE"}


async def _crm_tenant(client):
    tenant_id, key = await make_tenant()
    r = await client.patch(
        f"/api/v1/admin/tenants/{tenant_id}", headers=ADMIN, json={"crm_webhook_url": CRM_URL}
    )
    secret = r.json()["crm_webhook_secret"]
    assert secret.startswith("whsec_")
    return tenant_id, key, secret


async def _crm_events():
    async with SessionFactory() as s:
        return (
            await s.scalars(
                select(OutboxEventModel).where(OutboxEventModel.event_type == "CRM_SYNC")
            )
        ).all()


async def test_every_finished_call_reaches_crm_with_hr_fields(client):
    _, key, _ = await _crm_tenant(client)
    h = {"X-API-Key": key}
    await client.post(
        "/api/v1/contacts/import",
        headers=h,
        json={
            "contacts": [
                {"phone_number": "+998901110001", "first_name": "Ali", "crm_external_id": "AMO-42"}
            ]
        },
    )
    answered = (
        await client.post(
            "/api/v1/calls/trigger", headers=h, json={"phone_number": "+998901110001"}
        )
    ).json()
    missed = (
        await client.post(
            "/api/v1/calls/trigger", headers=h, json={"phone_number": "+998901110002"}
        )
    ).json()
    await client.post(
        "/vapi/webhook", headers=SECRET, json=end_of_call(answered["provider_call_id"], HOT)
    )
    na = end_of_call(missed["provider_call_id"], {}, reason="customer-did-not-answer")
    na["message"]["artifact"]["messages"] = []
    await client.post("/vapi/webhook", headers=SECRET, json=na)

    by_phone = {e.payload["contact"]["phone_number"]: e.payload for e in await _crm_events()}
    hot, nope = by_phone["+998901110001"], by_phone["+998901110002"]
    assert hot["event"] == "call.completed" and hot["version"] == 1
    assert hot["contact"]["crm_external_id"] == "AMO-42"
    # The 10 fields HR asked for:
    assert hot["call"]["status"] == "COMPLETED" and hot["call"]["is_answered"] is True
    assert hot["call"]["duration_seconds"] == 74
    q = hot["qualification"]
    assert q["category"] == "HOT" and q["manager_handoff_needed"] is True
    assert "follow_up_needed" in q and hot["summary"] and len(hot["transcript"]) == 2
    assert nope["call"]["is_answered"] is False and nope["call"]["status"] == "NO_ANSWER"
    assert nope["qualification"] is None


async def test_delivery_is_signed_and_idempotent(client):
    _, key, secret = await _crm_tenant(client)
    r = (
        await client.post(
            "/api/v1/calls/trigger",
            headers={"X-API-Key": key},
            json={"phone_number": "+998901110003"},
        )
    ).json()
    await client.post("/vapi/webhook", headers=SECRET, json=end_of_call(r["provider_call_id"], HOT))

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        d = OutboxDispatcher(
            SessionFactory, FakeTelegram(), CrmWebhookClient(http), 3, recordings=FakeRecordings()
        )
        await d.process_batch(10)
    [req] = [r for r in seen if str(r.url) == CRM_URL]
    body = req.content
    ts = req.headers["x-ase-timestamp"]
    expected = (
        "sha256=" + hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    )
    assert hmac.compare_digest(req.headers["x-ase-signature"], expected)
    payload = json.loads(body)
    assert req.headers["idempotency-key"] == payload["event_id"]
    assert req.headers["x-ase-event"] == "call.completed"
    assert "Юнусабад" in body.decode()  # UTF-8, not \\u-escaped


async def test_permanent_crm_rejection_is_not_retried(client):
    _, key, _ = await _crm_tenant(client)
    r = (
        await client.post(
            "/api/v1/calls/trigger",
            headers={"X-API-Key": key},
            json={"phone_number": "+998901110004"},
        )
    ).json()
    await client.post("/vapi/webhook", headers=SECRET, json=end_of_call(r["provider_call_id"], HOT))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(400))
    ) as http:
        await OutboxDispatcher(
            SessionFactory, FakeTelegram(), CrmWebhookClient(http), 3, recordings=FakeRecordings()
        ).process_batch(10)
    [ev] = await _crm_events()
    assert ev.status == "FAILED" and ev.retry_count == 0


async def test_lead_stage_change_is_pushed_to_crm(client):
    _, key, _ = await _crm_tenant(client)
    h = {"X-API-Key": key}
    r = (
        await client.post(
            "/api/v1/calls/trigger", headers=h, json={"phone_number": "+998901110005"}
        )
    ).json()
    await client.post("/vapi/webhook", headers=SECRET, json=end_of_call(r["provider_call_id"], HOT))
    await client.patch(
        f"/api/v1/calls/{r['call_session_id']}/lead",
        headers=h,
        json={"stage": "WON", "note": "Договор подписан"},
    )
    updated = [e.payload for e in await _crm_events() if e.payload["event"] == "lead.updated"]
    assert updated[0]["qualification"]["lead_stage"] == "WON"
    assert updated[0]["qualification"]["manager_note"] == "Договор подписан"


async def test_admin_crm_test_and_secret_rotation(client):
    tenant_id, _, secret = await _crm_tenant(client)
    rotated = (
        await client.post(
            f"/api/v1/admin/tenants/{tenant_id}/crm-webhook/rotate-secret", headers=ADMIN
        )
    ).json()["crm_webhook_secret"]
    assert rotated != secret
    original = app.state.http
    app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(204)))
    try:
        ok = await client.post(f"/api/v1/admin/tenants/{tenant_id}/crm-webhook/test", headers=ADMIN)
        assert ok.json() == {"delivered": True, "status_code": 204}
        app.state.http = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(401))
        )
        bad = await client.post(
            f"/api/v1/admin/tenants/{tenant_id}/crm-webhook/test", headers=ADMIN
        )
        assert bad.json()["delivered"] is False
    finally:
        app.state.http = original
