from sqlalchemy import select

from app.core.database import SessionFactory
from app.modules.notification.application.formatting import callback_card, live_handoff_card
from app.modules.notification.infrastructure.models import OutboxEventModel
from app.modules.voice.infrastructure.models import CallSessionModel
from tests.helpers import SECRET, make_tenant


def tool_message(call_id: str, assistant_id: str, calls: list[tuple[str, str, object]]) -> dict:
    return {
        "message": {
            "type": "tool-calls",
            "call": {"id": call_id, "type": "webCall", "assistantId": assistant_id},
            "toolCallList": [
                {"id": tid, "type": "function", "function": {"name": name, "arguments": args}}
                for tid, name, args in calls
            ],
        }
    }


async def test_tools_record_actions_alert_manager_and_answer_vapi(client):
    await make_tenant(vapi_assistant_id="asst-tools")
    msg = tool_message(
        "live-1",
        "asst-tools",
        [
            (
                "t1",
                "notify_manager_now",
                {
                    "reason": "Готов к просмотру сегодня",
                    "urgency": "high",
                    "customer_request": "3-комнатная, Юнусабад",
                },
            ),
            ("t2", "schedule_callback", '{"when": "завтра после 18:00", "note": "на работе"}'),
            ("t3", "schedule_callback", {}),
            ("t4", "hack_the_planet", {}),
        ],
    )
    r = await client.post("/vapi/webhook", headers=SECRET, json=msg)
    assert r.status_code == 200
    results = {x["toolCallId"]: x for x in r.json()["results"]}
    assert "уведомлён" in results["t1"]["result"]
    # Anonymous web caller: cannot be dialled back, so a manager is asked to call.
    assert results["t2"]["result"].startswith("Записала: перезвонить завтра после 18:00.")
    assert "error" in results["t3"] and "result" not in results["t3"]
    assert "error" in results["t4"]

    # Vapi retrying the same tool call must not alert twice.
    await client.post(
        "/vapi/webhook",
        headers=SECRET,
        json=tool_message("live-1", "asst-tools", [("t1", "notify_manager_now", {"reason": "x"})]),
    )
    async with SessionFactory() as s:
        call = await s.scalar(select(CallSessionModel))
        types = [a["type"] for a in call.agent_actions]
        assert types[:2] == ["notify_manager_now", "schedule_callback"]
        events = sorted(e.event_type for e in await s.scalars(select(OutboxEventModel)))
        assert events == ["CALLBACK_REQUEST", "LIVE_HANDOFF_ALERT"]


async def test_tool_call_for_unknown_call_returns_error_not_500(client):
    r = await client.post(
        "/vapi/webhook",
        headers=SECRET,
        json=tool_message("ghost", "nobody", [("t1", "notify_manager_now", {})]),
    )
    assert r.status_code == 200 and "error" in r.json()["results"][0]


def test_live_cards_escape_user_text():
    html = live_handoff_card(
        {"urgency": "high", "customer_request": "<script>", "phone_number": "1"}
    )
    assert "СРОЧНО" in html and "&lt;script&gt;" in html
    assert "&lt;b&gt;" in callback_card({"when": "<b>завтра</b>"})


async def test_callback_with_time_is_dialled_automatically(client):
    from datetime import UTC, datetime, timedelta

    from app.modules.campaign.infrastructure.models import CampaignContactModel, CampaignModel
    from app.modules.voice.application.dialer import CampaignDialer
    from tests.helpers import FakeVapi

    _, key = await make_tenant(vapi_assistant_id="asst-cb")
    call = (
        await client.post(
            "/api/v1/calls/trigger",
            headers={"X-API-Key": key},
            json={"phone_number": "+998901112299"},
        )
    ).json()
    at = (datetime.now(UTC) + timedelta(minutes=1)).replace(microsecond=0)
    msg = tool_message(
        call["provider_call_id"],
        "asst-cb",
        [("c1", "schedule_callback", {"when": "через минуту", "callback_at": at.isoformat()})],
    )
    r = await client.post("/vapi/webhook", headers=SECRET, json=msg)
    assert "автоматически" in r.json()["results"][0]["result"]
    async with SessionFactory() as s:
        camp = await s.scalar(select(CampaignModel).where(CampaignModel.type == "FOLLOW_UP"))
        item = await s.scalar(select(CampaignContactModel))
        assert camp.status == "RUNNING" and item.status == "QUEUED" and item.next_attempt_at == at
        # finish the original call so the contact is free to be dialled again
        await s.execute(CallSessionModel.__table__.update().values(call_status="COMPLETED"))
        # open the window all day so the test does not depend on the wall clock
        await s.execute(
            CampaignModel.__table__.update().values(
                call_window_start=datetime.min.time(), call_window_end=datetime.max.time()
            )
        )
        await s.commit()

    vapi = FakeVapi()
    assert (
        await CampaignDialer(SessionFactory, vapi, clock=lambda: at - timedelta(seconds=30)).tick()
        == 0
    )
    assert (
        await CampaignDialer(SessionFactory, vapi, clock=lambda: at + timedelta(seconds=1)).tick()
        == 1
    )
    assert vapi.calls[0]["customer_number"] == "+998901112299"


def test_parse_callback_at_rules():
    from datetime import UTC, datetime, timedelta

    from app.modules.campaign.application.followups import parse_callback_at

    now = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)
    local = parse_callback_at("2026-10-13T18:00", "Asia/Tashkent", now)
    assert local == datetime(2026, 10, 13, 13, 0, tzinfo=UTC)
    assert parse_callback_at("2026-10-12T18:00", "Asia/Tashkent", now) is None  # past
    assert parse_callback_at("2027-01-01T10:00", "Asia/Tashkent", now) is None  # > 30 days
    assert parse_callback_at("завтра", "Asia/Tashkent", now) is None
    assert parse_callback_at(None, "Asia/Tashkent", now) is None
    soon = parse_callback_at((now - timedelta(minutes=2)).isoformat(), "UTC", now)
    assert soon == now  # slightly-past "right now" is clamped, not rejected
