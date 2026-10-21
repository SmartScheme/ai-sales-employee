import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.campaign.application.outcomes import record_call_outcome
from app.modules.campaign.domain.entities import (
    ANONYMOUS_CALLER,
    InvalidPhoneNumberError,
    normalize_phone,
)
from app.modules.campaign.infrastructure.models import ContactModel
from app.modules.notification.application.crm_events import (
    CALL_COMPLETED,
    call_completed_payload,
    enqueue_crm_event,
)
from app.modules.notification.application.outbox import enqueue
from app.modules.notification.domain.events import OutboxEventType
from app.modules.qualification.domain.entities import (
    ExtractedLeadFacts,
    QualificationPolicy,
    QualificationResult,
)
from app.modules.qualification.domain.rules import qualify
from app.modules.qualification.infrastructure.models import QualificationModel
from app.modules.tenant.application.queries import get_tenant
from app.modules.tenant.domain.entities import Tenant
from app.modules.tenant.infrastructure.models import TenantModel
from app.modules.voice.application.agent_tools import run_tool
from app.modules.voice.domain.entities import (
    CallDirection,
    CallOutcome,
    CallStatus,
    can_transition,
)
from app.modules.voice.infrastructure import vapi_payload
from app.modules.voice.infrastructure.models import CallSessionModel

logger = logging.getLogger(__name__)

_MOODS = {"positive", "neutral", "negative"}
_LIVE_STATUS_MAP = {"ringing": CallStatus.RINGING, "in-progress": CallStatus.ANSWERED}


class ProcessVapiWebhookUseCase:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def execute(self, message: dict) -> dict | None:
        """Returns a response body for message types that need one (tool-calls)."""
        kind = message.get("type")
        if kind == "status-update":
            await self._on_status_update(message)
        elif kind == "end-of-call-report":
            await self._on_end_of_call(message)
        elif kind == "tool-calls":
            return await self._on_tool_calls(message)
        return None

    async def _on_tool_calls(self, message: dict) -> dict:
        calls = vapi_payload.tool_calls_of(message)
        row = await self._find_or_create_session(message)
        tenant = await get_tenant(self._session, row.tenant_id) if row else None
        results = []
        for tool_call_id, name, args in calls:
            if row is None or tenant is None:
                results.append({"toolCallId": tool_call_id, "error": "Звонок не найден"})
                continue
            result, error = await run_tool(self._session, tenant, row, tool_call_id, name, args)
            entry = {"toolCallId": tool_call_id}
            entry.update({"result": result} if result is not None else {"error": error})
            results.append(entry)
        await self._session.commit()
        return {"results": results}

    async def _find_session_for_update(self, message: dict) -> CallSessionModel | None:
        provider_id = vapi_payload.call_id_of(message)
        if provider_id:
            row = await self._session.scalar(
                select(CallSessionModel)
                .where(CallSessionModel.vapi_call_id == provider_id)
                .with_for_update()
            )
            if row:
                return row
        # Webhook raced ahead of TriggerCall saving vapi_call_id: fall back to our metadata,
        # requiring tenant_id to match so a forged id alone cannot touch another tenant.
        meta = vapi_payload.metadata_of(message)
        try:
            session_id = UUID(meta.get("call_session_id", ""))
            tenant_id = UUID(meta.get("tenant_id", ""))
        except ValueError:
            return None
        row = await self._session.scalar(
            select(CallSessionModel)
            .where(CallSessionModel.id == session_id, CallSessionModel.tenant_id == tenant_id)
            .with_for_update()
        )
        if row and provider_id and row.vapi_call_id is None:
            row.vapi_call_id = provider_id
        return row

    async def _find_or_create_session(self, message: dict) -> CallSessionModel | None:
        row = await self._find_session_for_update(message)
        if row is None and not vapi_payload.metadata_of(message).get("call_session_id"):
            row = await self._create_inbound_session(message)
        return row

    async def _resolve_tenant_id(self, message: dict) -> UUID | None:
        """Route a call we did not start to its tenant: by phone number, then by assistant."""
        assistant_id = vapi_payload.assistant_id_of(message)
        for column, value in (
            (TenantModel.vapi_phone_number_id, vapi_payload.phone_number_id_of(message)),
            (TenantModel.vapi_assistant_id, assistant_id),
            (TenantModel.vapi_outbound_assistant_id, assistant_id),
        ):
            if not value:
                continue
            ids = (
                await self._session.scalars(
                    select(TenantModel.id).where(column == value, TenantModel.is_active.is_(True))
                )
            ).all()
            if len(ids) == 1:
                return ids[0]
            if len(ids) > 1:
                logger.error("webhook_ambiguous_tenant %s=%s", column.key, value)
                return None
        return None

    async def _create_inbound_session(self, message: dict) -> CallSessionModel | None:
        provider_id = vapi_payload.call_id_of(message)
        if not provider_id:
            return None
        tenant_id = await self._resolve_tenant_id(message)
        if tenant_id is None:
            return None

        raw_number = vapi_payload.customer_number_of(message)
        try:
            phone = normalize_phone(raw_number or "")
        except InvalidPhoneNumberError:
            phone = ANONYMOUS_CALLER  # withheld/web call: still keep the conversation
        contact_stmt = insert(ContactModel).values(tenant_id=tenant_id, phone_number=phone)
        contact_id = (
            await self._session.execute(
                contact_stmt.on_conflict_do_update(
                    constraint="uq_tenant_phone",
                    set_={"phone_number": contact_stmt.excluded.phone_number},
                ).returning(ContactModel.id)
            )
        ).scalar_one()

        # status-update and end-of-call-report can race; the unique vapi_call_id decides.
        await self._session.execute(
            insert(CallSessionModel)
            .values(
                tenant_id=tenant_id,
                contact_id=contact_id,
                vapi_call_id=provider_id,
                phone_number=phone,
                direction=CallDirection.INBOUND,
                call_status=CallStatus.INITIATED,
            )
            .on_conflict_do_nothing(index_elements=["vapi_call_id"])
        )
        logger.info("inbound_call_registered tenant=%s vapi=%s", tenant_id, provider_id)
        return await self._session.scalar(
            select(CallSessionModel)
            .where(CallSessionModel.vapi_call_id == provider_id)
            .with_for_update()
        )

    async def _on_status_update(self, message: dict) -> None:
        new_status = _LIVE_STATUS_MAP.get(str(message.get("status")))
        if new_status is None:
            return  # "ended" is handled by end-of-call-report, which carries the reason.
        row = await self._find_or_create_session(message)
        if row is None:
            logger.warning("webhook_unroutable_call type=status-update")
            return
        if can_transition(CallStatus(row.call_status), new_status):
            row.call_status = new_status
            if new_status == CallStatus.ANSWERED:
                row.is_answered = True
        await self._session.commit()

    async def _on_end_of_call(self, message: dict) -> None:
        row = await self._find_or_create_session(message)
        if row is None:
            logger.warning("webhook_unroutable_call type=end-of-call-report")
            return
        if row.ended_at is not None:
            logger.info("webhook_duplicate call=%s", row.id)  # Vapi retry; already processed.
            await self._session.rollback()
            return

        outcome = vapi_payload.parse_end_of_call_report(message)
        row.call_status = outcome.status
        row.ended_reason = outcome.ended_reason
        row.is_answered = row.is_answered or outcome.was_answered
        row.duration_seconds = outcome.duration_seconds
        row.recording_url = outcome.recording_url
        row.cost_usd = outcome.cost_usd
        row.ended_at = outcome.ended_at or datetime.now(UTC)
        if outcome.status != CallStatus.FAILED:
            row.error_message = None  # clear a stale-call reaper mark if the report was late

        result: QualificationResult | None = None
        qualification: QualificationModel | None = None
        tenant = await get_tenant(self._session, row.tenant_id)
        if outcome.was_answered and tenant is not None:
            result = qualify(
                ExtractedLeadFacts.from_raw(outcome.structured_data),
                QualificationPolicy.from_tenant_settings(tenant.settings),
            )
            qualification = _qualification_row(row, outcome, result)
            self._session.add(qualification)
            await self._enqueue_dispatch(tenant, row, outcome, result)
            logger.info("call_qualified call=%s category=%s", row.id, result.category)

        if tenant is not None and tenant.crm_webhook_url:
            # Every finished call goes to the CRM — answered or not — with the full record.
            await self._session.flush()
            contact = await self._session.get(ContactModel, row.contact_id)
            await enqueue_crm_event(
                self._session,
                tenant,
                CALL_COMPLETED,
                dedup_key=f"call:{row.id}",
                data=call_completed_payload(
                    tenant=tenant,
                    call=row,
                    contact=contact,
                    qualification=qualification,
                    transcript=outcome.transcript,
                    summary=outcome.summary,
                ),
            )

        await record_call_outcome(
            self._session,
            call_session_id=row.id,
            campaign_id=row.campaign_id,
            contact_id=row.contact_id,
            call_status=outcome.status,
            lead_category=result.category if result else None,
            asked_not_to_call=bool(result and result.facts.asked_not_to_call),
            now=datetime.now(UTC),
        )
        # Session update, qualification, queue progress and outbox events commit atomically.
        await self._session.commit()

    async def _enqueue_dispatch(
        self,
        tenant: Tenant,
        row: CallSessionModel,
        outcome: CallOutcome,
        result: QualificationResult,
    ) -> None:
        contact = await self._session.get(ContactModel, row.contact_id)
        spoken_name = (outcome.structured_data or {}).get("customer_name")
        if isinstance(spoken_name, str) and spoken_name.strip() and contact is not None:
            if not contact.first_name and contact.phone_number != ANONYMOUS_CALLER:
                contact.first_name = spoken_name.strip()[:100]
        payload = {
            "call_session_id": str(row.id),
            "tenant_name": tenant.name,
            "contact_name": (contact.first_name if contact else None)
            or (spoken_name.strip()[:100] if isinstance(spoken_name, str) else None),
            "phone_number": row.phone_number,
            "direction": row.direction,
            "category": result.category,
            "target_region": result.facts.target_region,
            "budget": result.facts.budget,
            "purpose": result.facts.purpose,
            "summary": outcome.summary,
            "recording_url": outcome.recording_url,
            "duration_seconds": outcome.duration_seconds,
            "follow_up_reason": result.follow_up_reason,
        }
        chat_ids: list[str] = []
        if tenant.telegram_chat_id:
            chat_ids.append(tenant.telegram_chat_id)
        admin_chat = (tenant.settings or {}).get("admin_telegram_chat_id")
        if admin_chat and str(admin_chat) not in chat_ids:
            chat_ids.append(str(admin_chat))

        for chat_id in chat_ids:
            await enqueue(
                self._session,
                tenant_id=tenant.id,
                event_type=OutboxEventType.HOT_LEAD_ALERT,
                dedup_key=f"lead_alert:{row.id}:{chat_id}",
                payload={**payload, "chat_id": chat_id},
            )
            if row.vapi_call_id and (outcome.duration_seconds or 0) > 0:
                await enqueue(
                    self._session,
                    tenant_id=tenant.id,
                    event_type=OutboxEventType.HOT_LEAD_RECORDING,
                    dedup_key=f"call_recording:{row.id}:{chat_id}",
                    payload={
                        "call_session_id": str(row.id),  # lets erasure find this payload
                        "chat_id": chat_id,
                        "provider_call_id": row.vapi_call_id,
                        "phone_number": row.phone_number,
                        "contact_name": payload["contact_name"],
                        "tenant_name": tenant.name,
                        "duration_seconds": outcome.duration_seconds,
                        "category": result.category,
                        "summary": outcome.summary,
                    },
                )


def _str(data: dict, key: str, limit: int = 255) -> str | None:
    value = data.get(key)
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


def _qualification_row(
    row: CallSessionModel, outcome: CallOutcome, result: QualificationResult
) -> QualificationModel:
    data = outcome.structured_data or {}
    mood = _str(data, "customer_mood", 20)
    objections = data.get("objections")
    if isinstance(objections, str):
        objections = [objections]
    return QualificationModel(
        property_type=_str(data, "property_type"),
        timeline=_str(data, "timeline"),
        customer_mood=mood.lower() if mood and mood.lower() in _MOODS else None,
        objections=[o.strip()[:200] for o in objections or [] if isinstance(o, str) and o.strip()][
            :10
        ],
        next_step=_str(data, "next_step", 500),
        ai_score=outcome.ai_score,
        tenant_id=row.tenant_id,
        call_session_id=row.id,
        lead_status=result.category,
        is_relevant=result.is_relevant,
        target_region=result.facts.target_region,
        budget=result.facts.budget,
        purpose=result.facts.purpose,
        ai_summary=outcome.summary,
        transcript=outcome.transcript,
        raw_extraction=outcome.raw_structured_data,
        follow_up_needed=result.follow_up_needed,
        follow_up_reason=result.follow_up_reason,
        manager_handoff_needed=result.manager_handoff_needed,
        manager_handoff_reason=result.manager_handoff_reason,
        lead_stage="NEW",  # set explicitly: server defaults aren't loaded after an async flush
    )
