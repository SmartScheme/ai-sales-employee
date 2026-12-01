"""End-to-end: trigger call -> Vapi webhooks -> qualification -> outbox -> Telegram.

Requires `docker compose up -d` (Postgres on :5433). Vapi and Telegram are faked.
"""

import uuid

import httpx
from sqlalchemy import select, text

import app.core.models  # noqa: F401
from app.core.database import SessionFactory
from app.modules.notification.application.dispatcher import OutboxDispatcher
from app.modules.notification.domain.events import PermanentDeliveryError
from app.modules.notification.infrastructure.crm_webhook import CrmWebhookClient
from app.modules.notification.infrastructure.models import OutboxEventModel
from app.modules.qualification.infrastructure.models import QualificationModel
from app.modules.voice.infrastructure.models import CallSessionModel
from tests.helpers import SECRET, FakeRecordings, FakeTelegram, end_of_call, make_tenant

HOT = {
    "is_relevant": True,
    "target_region": "Юнусабад",
    "budget": "120 000 $",
    "purpose": "OWN_USE",
    "agreed_to_broker_contact": True,
    "wants_callback_later": False,
}


async def test_full_hot_lead_flow(client):
    _, key = await make_tenant()
    r = await client.post(
        "/api/v1/calls/trigger",
        headers={"X-API-Key": key},
        json={"phone_number": "+998 90 123 45 67", "first_name": "Алишер"},
    )
    assert r.status_code == 202, r.text
    body = r.json()
    vapi_id = body["provider_call_id"]
    sent = client.fake_vapi.calls[0]
    assert sent["customer_number"] == "+998901234567"
    assert sent["variable_values"]["agency_name"] == "Demo Realty"

    # Duplicate trigger while the call is live is rejected.
    r2 = await client.post(
        "/api/v1/calls/trigger", headers={"X-API-Key": key}, json={"phone_number": "+998901234567"}
    )
    assert r2.status_code == 409

    for status in ("ringing", "in-progress"):
        r = await client.post(
            "/api/v1/webhooks/vapi",
            headers=SECRET,
            json={"message": {"type": "status-update", "status": status, "call": {"id": vapi_id}}},
        )
        assert r.status_code == 200

    payload = end_of_call(vapi_id, HOT)
    assert (
        await client.post("/api/v1/webhooks/vapi", headers=SECRET, json=payload)
    ).status_code == 200
    # Vapi retry of the same report must not duplicate anything.
    assert (
        await client.post("/api/v1/webhooks/vapi", headers=SECRET, json=payload)
    ).status_code == 200

    async with SessionFactory() as s:
        call = await s.get(CallSessionModel, uuid.UUID(body["call_session_id"]))
        assert call.call_status == "COMPLETED" and call.is_answered and call.duration_seconds == 74
        quals = (await s.scalars(select(QualificationModel))).all()
        events = (await s.scalars(select(OutboxEventModel))).all()
    assert len(quals) == 1 and quals[0].lead_status == "HOT"
    assert sorted(e.event_type for e in events) == ["HOT_LEAD_ALERT", "HOT_LEAD_RECORDING"]

    leads = await client.get(
        "/api/v1/leads?lead_status=HOT&include_transcript=true", headers={"X-API-Key": key}
    )
    assert leads.status_code == 200
    [lead] = leads.json()
    assert lead["first_name"] == "Алишер" and len(lead["transcript"]) == 2

    # Outbox: the first delivery fails transiently and is retried; both events end up sent.
    tg = FakeTelegram()
    tg.fail_times = 1
    async with httpx.AsyncClient() as http:
        d = OutboxDispatcher(
            SessionFactory, tg, CrmWebhookClient(http), max_attempts=3, recordings=FakeRecordings()
        )
        assert await d.process_batch(10) == 2
        async with SessionFactory() as s:
            pending = (
                await s.scalars(
                    select(OutboxEventModel).where(OutboxEventModel.status == "PENDING")
                )
            ).all()
            assert len(pending) <= 1 and all(e.retry_count == 1 for e in pending)
            await s.execute(text("UPDATE outbox_events SET next_attempt_at = now()"))
            await s.commit()
        await d.process_batch(10)
        async with SessionFactory() as s:
            statuses = {e.status for e in await s.scalars(select(OutboxEventModel))}
            assert statuses == {"PROCESSED"}
    assert len(tg.sent) == 1 and len(tg.audio) == 1
    chat_id, html = tg.sent[0]
    assert chat_id == "-100123" and "Юнусабад" in html and "запись звонка" in html
    assert tg.audio[0][1] == b"RIFF-fake-wav"


async def test_no_answer_creates_no_qualification(client):
    _, key = await make_tenant()
    r = await client.post(
        "/api/v1/calls/trigger", headers={"X-API-Key": key}, json={"phone_number": "+998901112233"}
    )
    vapi_id = r.json()["provider_call_id"]
    msg = end_of_call(vapi_id, {}, reason="customer-did-not-answer")
    msg["message"]["artifact"]["messages"] = []
    await client.post("/api/v1/webhooks/vapi", headers=SECRET, json=msg)
    async with SessionFactory() as s:
        call = await s.scalar(select(CallSessionModel))
        assert call.call_status == "NO_ANSWER" and not call.is_answered
        assert await s.scalar(select(QualificationModel)) is None
        assert await s.scalar(select(OutboxEventModel)) is None


async def test_webhook_before_id_saved_uses_metadata_with_tenant_check(client):
    tenant_a, key = await make_tenant()
    tenant_b, _ = await make_tenant()
    r = await client.post(
        "/api/v1/calls/trigger", headers={"X-API-Key": key}, json={"phone_number": "+998901112244"}
    )
    session_id = r.json()["call_session_id"]
    # Forged metadata pointing at A's session but claiming tenant B: ignored.
    forged = end_of_call("other-id", HOT)
    forged["message"]["call"]["metadata"] = {
        "call_session_id": session_id,
        "tenant_id": str(tenant_b),
    }
    await client.post("/api/v1/webhooks/vapi", headers=SECRET, json=forged)
    async with SessionFactory() as s:
        assert await s.scalar(select(QualificationModel)) is None
    # Correct metadata with an unknown provider id is accepted (race-condition path).
    ok = end_of_call("race-id", HOT)
    ok["message"]["call"]["metadata"] = {"call_session_id": session_id, "tenant_id": str(tenant_a)}
    await client.post("/api/v1/webhooks/vapi", headers=SECRET, json=ok)
    async with SessionFactory() as s:
        assert (await s.scalar(select(QualificationModel))).lead_status == "HOT"


async def test_auth_and_tenant_isolation(client):
    _, key_a = await make_tenant()
    _, key_b = await make_tenant()
    r = await client.post(
        "/api/v1/calls/trigger",
        headers={"X-API-Key": key_a},
        json={"phone_number": "+998901112255"},
    )
    call_id = r.json()["call_session_id"]
    assert (
        await client.get(f"/api/v1/calls/{call_id}", headers={"X-API-Key": key_a})
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/calls/{call_id}", headers={"X-API-Key": key_b})
    ).status_code == 404
    assert (await client.get("/api/v1/leads")).status_code == 401
    bad = await client.post(
        "/api/v1/webhooks/vapi",
        headers={"X-Vapi-Secret": "nope"},
        json={"message": {"type": "status-update"}},
    )
    assert bad.status_code == 401


async def test_vapi_failure_marks_call_failed(client):
    _, key = await make_tenant()
    client.fake_vapi.fail = True
    r = await client.post(
        "/api/v1/calls/trigger", headers={"X-API-Key": key}, json={"phone_number": "+998901112266"}
    )
    assert r.status_code == 502
    async with SessionFactory() as s:
        call = await s.scalar(select(CallSessionModel))
        assert call.call_status == "FAILED" and call.error_message


async def test_unconfigured_tenant_and_bad_phone(client):
    _, key = await make_tenant(vapi_assistant_id=None)
    r = await client.post(
        "/api/v1/calls/trigger", headers={"X-API-Key": key}, json={"phone_number": "+998901112277"}
    )
    assert r.status_code == 409
    _, key2 = await make_tenant()
    r = await client.post(
        "/api/v1/calls/trigger", headers={"X-API-Key": key2}, json={"phone_number": "12345"}
    )
    assert r.status_code == 422


async def test_permanent_delivery_error_fails_without_retry():
    tenant_id, _ = await make_tenant()

    class BrokenTelegram:
        async def send_html(self, chat_id, html):
            raise PermanentDeliveryError("chat not found")

    async with SessionFactory() as s, s.begin():
        s.add(
            OutboxEventModel(
                tenant_id=tenant_id,
                event_type="HOT_LEAD_ALERT",
                dedup_key="x",
                payload={"chat_id": "1"},
            )
        )
    async with httpx.AsyncClient() as http:
        d = OutboxDispatcher(SessionFactory, BrokenTelegram(), CrmWebhookClient(http), 5)
        await d.process_batch(5)
    async with SessionFactory() as s:
        ev = await s.scalar(select(OutboxEventModel))
        assert ev.status == "FAILED" and ev.retry_count == 0


def inbound_report(call_id: str, phone_number_id: str, structured: dict, caller="+998935550011"):
    msg = end_of_call(call_id, structured)
    msg["message"]["call"].update(
        {
            "type": "inboundPhoneCall",
            "phoneNumberId": phone_number_id,
            "assistantId": "dashboard-assistant",
            "customer": {"number": caller},
        }
    )
    return msg


async def test_inbound_call_creates_session_and_hot_lead_via_short_path(client):
    tenant_id, key = await make_tenant(vapi_phone_number_id="pn-inbound")
    await make_tenant(vapi_phone_number_id="pn-other")  # must not receive the call
    dashboard_fields = {"region": "Мирабад", "budget": "90 000 $", "investment_intent": "для себя"}

    status = {
        "message": {
            "type": "status-update",
            "status": "in-progress",
            "call": {
                "id": "in-1",
                "phoneNumberId": "pn-inbound",
                "customer": {"number": "+998935550011"},
            },
        }
    }
    assert (await client.post("/vapi/webhook", headers=SECRET, json=status)).status_code == 200
    report = inbound_report("in-1", "pn-inbound", dashboard_fields)
    assert (await client.post("/vapi/webhook", headers=SECRET, json=report)).status_code == 200
    assert (await client.post("/vapi/webhook", headers=SECRET, json=report)).status_code == 200

    async with SessionFactory() as s:
        [call] = (await s.scalars(select(CallSessionModel))).all()
        assert call.tenant_id == tenant_id and call.direction == "INBOUND"
        assert call.phone_number == "+998935550011" and call.call_status == "COMPLETED"
        [q] = (await s.scalars(select(QualificationModel))).all()
        assert (q.lead_status, q.target_region, q.purpose) == ("HOT", "Мирабад", "OWN_USE")
        assert q.raw_extraction == dashboard_fields
        ev = await s.scalar(
            select(OutboxEventModel).where(OutboxEventModel.event_type == "HOT_LEAD_ALERT")
        )
        assert ev.payload["direction"] == "INBOUND"

    calls = await client.get(f"/api/v1/calls/{call.id}", headers={"X-API-Key": key})
    assert calls.status_code == 200


async def test_inbound_falls_back_to_assistant_and_handles_anonymous_caller(client):
    tenant_id, _ = await make_tenant(vapi_assistant_id="dashboard-assistant")
    msg = inbound_report("in-2", "unknown-pn", {"is_relevant": False}, caller=None)
    msg["message"]["call"]["customer"] = {}
    await client.post("/vapi/webhook", headers=SECRET, json=msg)
    async with SessionFactory() as s:
        call = await s.scalar(select(CallSessionModel))
        assert call.tenant_id == tenant_id and call.phone_number == "anonymous"
        q = await s.scalar(select(QualificationModel))
        assert q.lead_status == "NOT_INTERESTED"
        # Every answered call is reported to the managers' chat, not only HOT ones.
        events = (await s.scalars(select(OutboxEventModel))).all()
        assert sorted(e.event_type for e in events) == ["HOT_LEAD_ALERT", "HOT_LEAD_RECORDING"]
        assert all(e.payload["category"] == "NOT_INTERESTED" for e in events)


async def test_unroutable_inbound_call_is_ignored(client):
    await make_tenant()
    msg = inbound_report("in-3", "nobody", {"region": "x"})
    msg["message"]["call"]["assistantId"] = "nobody"
    assert (await client.post("/vapi/webhook", headers=SECRET, json=msg)).status_code == 200
    async with SessionFactory() as s:
        assert await s.scalar(select(CallSessionModel)) is None


async def test_silent_call_is_not_qualified_even_if_llm_says_not_relevant(client):
    """Regression: a customer whose mic sent no audio was labelled NOT_INTERESTED."""
    await make_tenant(vapi_assistant_id="asst-silent")
    msg = end_of_call("silent-1", {"is_relevant": False}, reason="silence-timed-out")
    msg["message"]["call"].update({"type": "webCall", "assistantId": "asst-silent"})
    msg["message"]["artifact"]["messages"] = [{"role": "bot", "message": "Здравствуйте!"}]
    await client.post("/vapi/webhook", headers=SECRET, json=msg)
    async with SessionFactory() as s:
        call = await s.scalar(select(CallSessionModel))
        assert call.call_status == "NO_ANSWER" and not call.is_answered
        assert await s.scalar(select(QualificationModel)) is None
