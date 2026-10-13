"""Versioned events pushed to a tenant's CRM webhook (see docs/CRM_INTEGRATION.md).

Schema rules: additive changes only within a version; anything breaking bumps `version`."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notification.application.outbox import enqueue
from app.modules.notification.domain.events import OutboxEventType
from app.modules.tenant.domain.entities import Tenant

SCHEMA_VERSION = 1
CALL_COMPLETED = "call.completed"
LEAD_UPDATED = "lead.updated"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def call_completed_payload(
    *,
    tenant: Tenant,
    call: Any,
    contact: Any,
    qualification: Any | None,
    transcript: list[dict],
    summary: str | None,
) -> dict:
    """`call`/`contact`/`qualification` are ORM rows; only plain values leave this function."""
    return {
        "call": {
            "id": str(call.id),
            "provider_call_id": call.vapi_call_id,
            "direction": call.direction,
            "status": call.call_status,
            "is_answered": bool(call.is_answered),
            "duration_seconds": call.duration_seconds,
            "ended_reason": call.ended_reason,
            "created_at": _iso(call.created_at),
            "ended_at": _iso(call.ended_at),
            "cost_usd": float(call.cost_usd) if call.cost_usd is not None else None,
            "campaign_id": str(call.campaign_id) if call.campaign_id else None,
            "agent_actions": call.agent_actions or [],
        },
        "contact": {
            "id": str(contact.id) if contact else None,
            "phone_number": call.phone_number,
            "first_name": contact.first_name if contact else None,
            "crm_external_id": contact.crm_external_id if contact else None,
        },
        "qualification": None
        if qualification is None
        else {
            "category": qualification.lead_status,
            "is_relevant": qualification.is_relevant,
            "target_region": qualification.target_region,
            "budget": qualification.budget,
            "purpose": qualification.purpose,
            "follow_up_needed": qualification.follow_up_needed,
            "follow_up_reason": qualification.follow_up_reason,
            "manager_handoff_needed": qualification.manager_handoff_needed,
            "manager_handoff_reason": qualification.manager_handoff_reason,
            "lead_stage": qualification.lead_stage,
            "property_type": qualification.property_type,
            "timeline": qualification.timeline,
            "customer_mood": qualification.customer_mood,
            "objections": qualification.objections or [],
            "next_step": qualification.next_step,
            "ai_score": qualification.ai_score,
        },
        "summary": summary,
        "transcript": transcript,
    }


async def enqueue_crm_event(
    session: AsyncSession, tenant: Tenant, event: str, dedup_key: str, data: dict
) -> None:
    if not tenant.crm_webhook_url:
        return
    await enqueue(
        session,
        tenant_id=tenant.id,
        event_type=OutboxEventType.CRM_SYNC,
        dedup_key=f"crm:{dedup_key}",
        payload={
            # Stable across retries/redeliveries so the receiver can deduplicate.
            "event_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"ase:{tenant.id}:{dedup_key}")),
            "event": event,
            "version": SCHEMA_VERSION,
            "occurred_at": datetime.now(UTC).isoformat(),
            "tenant": {"id": str(tenant.id), "slug": tenant.slug},
            # Top-level so contact erasure can find and purge this payload.
            "call_session_id": data.get("call", {}).get("id"),
            **data,
        },
    )
