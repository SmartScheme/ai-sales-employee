from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text, update

from app.core.database import SessionFactory
from app.modules.campaign.domain.policies import CallingWindow, RetryPolicy
from app.modules.campaign.infrastructure.models import CampaignContactModel, CampaignModel
from app.modules.tenant.infrastructure.models import TenantModel
from app.modules.voice.application.dialer import CampaignDialer
from app.modules.voice.infrastructure.models import CallSessionModel
from tests.helpers import SECRET, FakeVapi, end_of_call, make_tenant


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 1, 1, 4, 59, tzinfo=UTC), False),  # 09:59 local
        (datetime(2026, 1, 1, 5, 0, tzinfo=UTC), True),  # 10:00
        (datetime(2026, 1, 1, 15, 0, tzinfo=UTC), False),  # 20:00 (end exclusive)
    ],
)
def test_calling_window_uses_local_time(now, expected):
    assert CallingWindow(time(10), time(20), "Asia/Tashkent").is_open(now) is expected


def test_overnight_window_and_retry_policy():
    w = CallingWindow(time(22), time(2), "UTC")
    assert w.is_open(datetime(2026, 1, 1, 23, tzinfo=UTC))
    assert not w.is_open(datetime(2026, 1, 1, 12, tzinfo=UTC))
    p = RetryPolicy(2, timedelta(minutes=30))
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert p.next_attempt("NO_ANSWER", 1, now) == now + timedelta(minutes=30)
    assert p.next_attempt("NO_ANSWER", 2, now) is None
    assert p.next_attempt("COMPLETED", 1, now) is None


async def _campaign_with_contacts(client, key, phones, **campaign):
    body = {
        "title": "Pilot",
        "max_attempts": 2,
        "retry_delay_minutes": 30,
        "call_window_start": "00:00",
        "call_window_end": "23:59:59",
        **campaign,
    }
    c = (await client.post("/api/v1/campaigns", headers={"X-API-Key": key}, json=body)).json()
    r = await client.post(
        "/api/v1/contacts/import",
        headers={"X-API-Key": key},
        json={"campaign_id": c["id"], "contacts": [{"phone_number": p} for p in phones]},
    )
    assert r.json()["enqueued"] == len([p for p in phones if p.startswith("+")])
    started = await client.post(f"/api/v1/campaigns/{c['id']}/start", headers={"X-API-Key": key})
    assert started.status_code == 200
    return c["id"]


async def test_dialer_respects_concurrency_and_retries_no_answer(client):
    _, key = await make_tenant()  # max_concurrent_calls defaults to 2
    cid = await _campaign_with_contacts(
        client, key, ["+998900000001", "+998900000002", "+998900000003"]
    )
    vapi = FakeVapi()
    dialer = CampaignDialer(SessionFactory, vapi)

    assert await dialer.tick() == 2  # limited by concurrency
    assert await dialer.tick() == 0  # both slots busy

    # First call not answered -> requeued for retry; second answered -> done.
    async with SessionFactory() as s:
        calls = (
            await s.scalars(select(CallSessionModel).order_by(CallSessionModel.created_at))
        ).all()
    no_answer = end_of_call(calls[0].vapi_call_id, {}, reason="customer-did-not-answer")
    no_answer["message"]["artifact"]["messages"] = []
    await client.post("/vapi/webhook", headers=SECRET, json=no_answer)
    await client.post(
        "/vapi/webhook",
        headers=SECRET,
        json=end_of_call(calls[1].vapi_call_id, {"is_relevant": False}),
    )

    async with SessionFactory() as s:
        items = {i.contact_id: i for i in await s.scalars(select(CampaignContactModel))}
        first = items[calls[0].contact_id]
        assert (first.status, first.attempts, first.last_outcome) == ("QUEUED", 1, "NO_ANSWER")
        assert first.next_attempt_at > datetime.now(UTC) + timedelta(minutes=25)
        second = items[calls[1].contact_id]
        assert (second.status, second.last_outcome) == ("DONE", "NOT_INTERESTED")

    assert await dialer.tick() == 1  # third contact; the retry is not due yet
    later = CampaignDialer(
        SessionFactory, vapi, clock=lambda: datetime.now(UTC) + timedelta(hours=1)
    )
    async with SessionFactory() as s:  # third call finishes normally via its webhook
        third = await s.scalar(
            select(CallSessionModel).order_by(CallSessionModel.created_at.desc()).limit(1)
        )
    await client.post(
        "/vapi/webhook", headers=SECRET, json=end_of_call(third.vapi_call_id, {"is_relevant": True})
    )
    assert await later.tick() == 1  # retry of the first contact
    assert len(vapi.calls) == 4

    campaign = await client.get(f"/api/v1/campaigns/{cid}", headers={"X-API-Key": key})
    assert campaign.json()["progress"]["total"] == 3


async def test_dialer_skips_dnc_outside_window_and_completes(client):
    _, key = await make_tenant()
    # A window that is closed right now (starts in 2h, ends in 3h, local time).
    local_now = datetime.now(ZoneInfo("Asia/Tashkent"))
    closed_start = (local_now + timedelta(hours=2)).time().replace(microsecond=0)
    closed_end = (local_now + timedelta(hours=3)).time().replace(microsecond=0)
    await _campaign_with_contacts(
        client,
        key,
        ["+998900000011"],
        call_window_start=closed_start.isoformat(),
        call_window_end=closed_end.isoformat(),
    )
    vapi = FakeVapi()
    assert await CampaignDialer(SessionFactory, vapi).tick() == 0  # outside window

    async with SessionFactory() as s:
        await s.execute(text("UPDATE contacts SET do_not_call = true"))
        await s.execute(
            text("UPDATE campaigns SET call_window_start='00:00', call_window_end='23:59:59'")
        )
        await s.commit()
    assert await CampaignDialer(SessionFactory, vapi).tick() == 0
    assert vapi.calls == []
    async with SessionFactory() as s:
        item = await s.scalar(select(CampaignContactModel))
        assert (item.status, item.last_outcome) == ("SKIPPED", "DO_NOT_CALL")
        assert (await s.get(CampaignModel, item.campaign_id)).status == "COMPLETED"


async def test_reaper_releases_stuck_calls_and_late_report_still_counts(client):
    _, key = await make_tenant()
    await _campaign_with_contacts(client, key, ["+998900000021"])
    vapi = FakeVapi()
    await CampaignDialer(SessionFactory, vapi).tick()
    async with SessionFactory() as s:
        await s.execute(text("UPDATE call_sessions SET created_at = now() - interval '30 min'"))
        await s.commit()
    reaped = await CampaignDialer(SessionFactory, vapi).reap_stale_calls()
    assert reaped == 1
    async with SessionFactory() as s:
        call = await s.scalar(select(CallSessionModel))
        item = await s.scalar(select(CampaignContactModel))
        assert call.call_status == "FAILED" and item.status == "QUEUED"
    hot = {"is_relevant": True, "region": "Юнусабад", "budget": "1 млн"}
    await client.post("/vapi/webhook", headers=SECRET, json=end_of_call(call.vapi_call_id, hot))
    async with SessionFactory() as s:
        call = await s.scalar(select(CallSessionModel))
        assert call.call_status == "COMPLETED" and call.error_message is None


async def test_provider_failure_consumes_attempt_and_records_failure(client):
    _, key = await make_tenant()
    await _campaign_with_contacts(client, key, ["+998900000031"], max_attempts=1)
    vapi = FakeVapi()
    vapi.fail = True
    await CampaignDialer(SessionFactory, vapi).tick()
    async with SessionFactory() as s:
        item = await s.scalar(select(CampaignContactModel))
        assert item.status == "FAILED" and item.last_error and item.last_call_session_id


async def test_start_requires_outbound_config(client):
    _, key = await make_tenant(vapi_assistant_id=None)
    c = (
        await client.post("/api/v1/campaigns", headers={"X-API-Key": key}, json={"title": "x"})
    ).json()
    r = await client.post(f"/api/v1/campaigns/{c['id']}/start", headers={"X-API-Key": key})
    assert r.status_code == 409


async def test_concurrency_limit_is_per_tenant(client):
    tenant_id, key = await make_tenant()
    async with SessionFactory() as s:
        await s.execute(
            update(TenantModel).where(TenantModel.id == tenant_id).values(max_concurrent_calls=1)
        )
        await s.commit()
    await _campaign_with_contacts(client, key, ["+998900000041", "+998900000042"])
    assert await CampaignDialer(SessionFactory, FakeVapi()).tick() == 1
