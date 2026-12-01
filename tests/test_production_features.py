from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app.core.database import SessionFactory
from app.modules.campaign.infrastructure.models import ContactModel
from app.modules.identity.application.rate_limit import login_limiter
from app.modules.notification.application.formatting import daily_report_card
from app.modules.notification.infrastructure.models import OutboxEventModel
from app.modules.qualification.infrastructure.models import QualificationModel
from app.modules.reporting.application.daily_report import enqueue_due_daily_reports
from app.modules.voice.infrastructure.models import CallSessionModel
from tests.helpers import ADMIN, SECRET, end_of_call, make_tenant

CSRF = {"X-Requested-With": "dashboard"}
HOT = {"is_relevant": True, "region": "Юнусабад", "budget": "100k"}


@pytest.fixture(autouse=True)
def _reset_limiter():
    login_limiter._events.clear()


async def _hot_call(client, key, phone="+998901230001", name=None):
    body = {"phone_number": phone, **({"first_name": name} if name else {})}
    r = (await client.post("/api/v1/calls/trigger", headers={"X-API-Key": key}, json=body)).json()
    await client.post("/vapi/webhook", headers=SECRET, json=end_of_call(r["provider_call_id"], HOT))
    return r["call_session_id"]


async def test_lead_stage_note_and_filter(client):
    _, key = await make_tenant()
    h = {"X-API-Key": key}
    call_id = await _hot_call(client, key)
    r = await client.patch(
        f"/api/v1/calls/{call_id}/lead",
        headers=h,
        json={"stage": "MEETING", "note": "Показ в субботу 11:00"},
    )
    assert r.json() == {"lead_stage": "MEETING", "manager_note": "Показ в субботу 11:00"}
    assert (await client.get("/api/v1/calls?lead_stage=MEETING", headers=h)).json()["total"] == 1
    assert (await client.get("/api/v1/calls?lead_stage=WON", headers=h)).json()["total"] == 0
    bad = await client.patch(f"/api/v1/calls/{call_id}/lead", headers=h, json={"stage": "HACKED"})
    assert bad.status_code == 422


async def test_csv_export_is_excel_friendly_and_injection_safe(client):
    _, key = await make_tenant()
    await _hot_call(client, key, name='=HYPERLINK("http://evil")')
    r = await client.get("/api/v1/calls/export.csv", headers={"X-API-Key": key})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    text = r.content.decode("utf-8")
    assert text.startswith("﻿Дата,")
    assert "'=HYPERLINK" in text and "Юнусабад" in text


async def _owner_and_manager(client):
    tenant_id, key = await make_tenant()
    for email, role in (("owner@a.uz", "owner"), ("manager@a.uz", "manager")):
        r = await client.post(
            f"/api/v1/admin/tenants/{tenant_id}/users",
            headers=ADMIN,
            json={"email": email, "role": role, "password": "Str0ng-pass!"},
        )
        assert r.status_code == 201
    return tenant_id, key


async def _login(client, email, password="Str0ng-pass!"):
    client.cookies.clear()
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text


async def test_change_password_revokes_other_sessions(client):
    await _owner_and_manager(client)
    await _login(client, "owner@a.uz")
    other_device = client.cookies["ase_session"]
    await _login(client, "owner@a.uz")
    wrong = await client.post(
        "/api/v1/auth/change-password",
        headers=CSRF,
        json={"current_password": "nope", "new_password": "N3w-pass-word"},
    )
    assert wrong.status_code == 400
    weak = await client.post(
        "/api/v1/auth/change-password",
        headers=CSRF,
        json={"current_password": "Str0ng-pass!", "new_password": "short"},
    )
    assert weak.status_code == 422
    ok = await client.post(
        "/api/v1/auth/change-password",
        headers=CSRF,
        json={"current_password": "Str0ng-pass!", "new_password": "N3w-pass-word"},
    )
    assert ok.status_code == 204
    assert (await client.get("/api/v1/me")).status_code == 200  # this session survives
    client.cookies.set("ase_session", other_device)
    assert (await client.get("/api/v1/me")).status_code == 401  # other device signed out
    await _login(client, "owner@a.uz", "N3w-pass-word")


async def test_erasure_is_owner_only_and_removes_all_personal_data(client):
    _, key = await _owner_and_manager(client)
    call_id = await _hot_call(client, key, phone="+998901239999", name="Ali")
    async with SessionFactory() as s:
        contact_id = await s.scalar(select(ContactModel.id))
        assert await s.scalar(select(func.count(OutboxEventModel.id))) >= 1

    await _login(client, "manager@a.uz")
    denied = await client.delete(f"/api/v1/contacts/{contact_id}", headers=CSRF)
    assert denied.status_code == 403
    await _login(client, "owner@a.uz")
    assert (await client.delete(f"/api/v1/contacts/{contact_id}", headers=CSRF)).status_code == 204
    async with SessionFactory() as s:
        assert await s.get(ContactModel, contact_id) is None
        assert (
            await s.scalar(select(CallSessionModel).where(CallSessionModel.id == call_id)) is None
        )
        assert await s.scalar(select(QualificationModel)) is None
        assert await s.scalar(select(func.count(OutboxEventModel.id))) == 0


async def test_daily_report_once_per_local_day_after_hour(client):
    tenant_id, key = await make_tenant(settings={"market": "UZ"})
    await _hot_call(client, key)
    # Anchor to the day the call was just made, so the test does not depend on the calendar.
    tz = ZoneInfo("Asia/Tashkent")
    today = datetime.now(tz).date()
    early = datetime.combine(today, time(15, 0), tz).astimezone(UTC)
    late = datetime.combine(today, time(23, 59), tz).astimezone(UTC)
    assert await enqueue_due_daily_reports(SessionFactory, early) == 0
    assert await enqueue_due_daily_reports(SessionFactory, late) == 1
    assert await enqueue_due_daily_reports(SessionFactory, late) == 0  # deduplicated
    async with SessionFactory() as s:
        ev = await s.scalar(
            select(OutboxEventModel).where(OutboxEventModel.event_type == "DAILY_REPORT")
        )
    assert ev.payload["date"] == today.strftime("%d.%m.%Y")
    card = daily_report_card(ev.payload)
    assert "Итоги дня" in card and "HOT" in card


def test_daily_report_card_handles_quiet_day():
    assert "Звонков не было" in daily_report_card(
        {"tenant_name": "A", "date": "1", "calls_total": 0}
    )


async def test_anonymous_bucket_is_hidden_and_protected(client):
    tenant_id, key = await make_tenant(vapi_assistant_id="asst-web")
    msg = end_of_call("web-1", {"is_relevant": True})
    msg["message"]["call"].update({"type": "webCall", "assistantId": "asst-web", "customer": {}})
    await client.post("/vapi/webhook", headers=SECRET, json=msg)
    h = {"X-API-Key": key}
    assert (await client.get("/api/v1/contacts", headers=h)).json()["total"] == 0
    async with SessionFactory() as s:
        anon = await s.scalar(select(ContactModel).where(ContactModel.phone_number == "anonymous"))
    r = await client.delete(f"/api/v1/contacts/{anon.id}", headers=h)
    assert r.status_code == 409
    assert (await client.get("/api/v1/calls", headers=h)).json()["total"] == 1


async def test_russian_market_is_the_default(client):
    from app.modules.tenant.domain.market import country_code_default, timezone_of

    assert (timezone_of({}), country_code_default({})) == ("Europe/Moscow", "7")
    assert timezone_of({"market": "UZ"}) == "Asia/Tashkent"
    assert timezone_of({"market": "RU", "timezone": "Asia/Yekaterinburg"}) == "Asia/Yekaterinburg"
    _, key = await make_tenant()
    h = {"X-API-Key": key}
    r = await client.post(
        "/api/v1/contacts/import",
        headers=h,
        json={"contacts": [{"phone_number": "8 916 123-45-67"}, {"phone_number": "916 123 45 68"}]},
    )
    assert r.json()["upserted"] == 2
    phones = {
        c["phone_number"] for c in (await client.get("/api/v1/contacts", headers=h)).json()["items"]
    }
    assert phones == {"+79161234567", "+79161234568"}
    camp = (await client.post("/api/v1/campaigns", headers=h, json={"title": "Москва"})).json()
    assert camp["timezone"] == "Europe/Moscow"
    # Moscow 20:00 = 17:00 UTC -> digest due; 16:00 UTC (19:00 MSK) -> not yet
    assert (
        await enqueue_due_daily_reports(SessionFactory, datetime(2026, 10, 13, 16, 0, tzinfo=UTC))
        == 0
    )
    assert (
        await enqueue_due_daily_reports(SessionFactory, datetime(2026, 10, 13, 17, 0, tzinfo=UTC))
        == 1
    )
