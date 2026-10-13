"""Functions the voice agent can call mid-conversation (Vapi `tool-calls`).

Handlers must be fast (the caller is waiting on the line): they only record the action and
enqueue outbox events; delivery happens asynchronously in the worker."""

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.campaign.application.followups import parse_callback_at, schedule_follow_up
from app.modules.campaign.domain.entities import ANONYMOUS_CALLER
from app.modules.campaign.infrastructure.models import ContactModel
from app.modules.notification.application.outbox import enqueue
from app.modules.notification.domain.events import OutboxEventType
from app.modules.tenant.domain.entities import Tenant
from app.modules.tenant.domain.market import timezone_of
from app.modules.voice.infrastructure.models import CallSessionModel

logger = logging.getLogger(__name__)

NOTIFY_MANAGER = "notify_manager_now"
SCHEDULE_CALLBACK = "schedule_callback"


def _text(args: dict, key: str, limit: int = 500) -> str | None:
    value = args.get(key)
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


async def run_tool(
    session: AsyncSession,
    tenant: Tenant,
    call: CallSessionModel,
    tool_call_id: str,
    name: str,
    args: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Returns (result, error) — exactly one is set, as Vapi expects."""
    contact = await session.get(ContactModel, call.contact_id)
    base = {
        "call_session_id": str(call.id),
        "tenant_name": tenant.name,
        "contact_name": contact.first_name if contact else None,
        "phone_number": call.phone_number,
        "direction": call.direction,
    }

    if name == NOTIFY_MANAGER:
        action = {
            "type": NOTIFY_MANAGER,
            "reason": _text(args, "reason"),
            "customer_request": _text(args, "customer_request", 1000),
            "urgency": "high" if args.get("urgency") == "high" else "normal",
        }
        event = OutboxEventType.LIVE_HANDOFF_ALERT
        result = "Менеджер уведомлён и перезвонит клиенту в течение нескольких минут."
    elif name == SCHEDULE_CALLBACK:
        when = _text(args, "when", 200)
        if not when:
            return None, "Не указано время. Уточни у клиента, когда удобно перезвонить."
        action = {"type": SCHEDULE_CALLBACK, "when": when, "note": _text(args, "note")}
        tz = timezone_of(tenant.settings)
        at = parse_callback_at(args.get("callback_at"), tz, datetime.now(UTC))
        can_dial = call.phone_number != ANONYMOUS_CALLER and not (contact and contact.do_not_call)
        if at and can_dial:
            await schedule_follow_up(session, tenant.id, call.contact_id, at, tz)
            action["scheduled_at"] = at.isoformat()
            result = f"Записала. Перезвоню {when} автоматически."
        else:
            result = f"Записала: перезвонить {when}. Менеджер свяжется в это время."
        event = OutboxEventType.CALLBACK_REQUEST
    else:
        return None, f"Неизвестная функция {name}"

    action["at"] = datetime.now(UTC).isoformat()
    call.agent_actions = [*(call.agent_actions or []), action]  # reassign so JSONB is flushed
    if tenant.telegram_chat_id:
        await enqueue(
            session,
            tenant_id=tenant.id,
            event_type=event,
            dedup_key=f"tool:{call.id}:{tool_call_id}",
            payload={**base, **action, "chat_id": tenant.telegram_chat_id},
        )
    logger.info("agent_tool call=%s tool=%s", call.id, name)
    return result, None
