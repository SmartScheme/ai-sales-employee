import csv
import io
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.modules.campaign.domain.entities import InvalidPhoneNumberError
from app.modules.campaign.infrastructure.models import ContactModel
from app.modules.notification.application.crm_events import (
    LEAD_UPDATED,
    call_completed_payload,
    enqueue_crm_event,
)
from app.modules.qualification.infrastructure.models import QualificationModel
from app.modules.reporting.application import queries as reporting
from app.modules.reporting.application.queries import CallFilter
from app.modules.tenant.domain.errors import TenantNotConfiguredError
from app.modules.voice.application.trigger_call import (
    CallAlreadyInProgressError,
    CallPlacementError,
    CampaignNotFoundError,
    TriggerCallCommand,
    TriggerCallUseCase,
)
from app.modules.voice.infrastructure.models import CallSessionModel
from app.modules.voice.infrastructure.vapi_client import VoiceProviderError
from app.presentation.api.deps import CurrentTenant, DbSession, Vapi

router = APIRouter(prefix="/calls", tags=["calls"])

CallStatusParam = (
    Literal[
        "INITIATED", "RINGING", "ANSWERED", "NO_ANSWER", "BUSY", "VOICEMAIL", "COMPLETED", "FAILED"
    ]
    | None
)
LeadStatusParam = Literal["HOT", "WARM", "COLD", "NOT_INTERESTED"] | None
LeadStage = Literal["NEW", "IN_PROGRESS", "MEETING", "WON", "LOST"]


class LeadUpdate(BaseModel):
    stage: LeadStage | None = None
    note: str | None = Field(default=None, max_length=2000)


_CSV_COLUMNS = [
    ("created_at", "Дата"),
    ("direction", "Направление"),
    ("phone_number", "Телефон"),
    ("first_name", "Имя"),
    ("call_status", "Статус звонка"),
    ("is_answered", "Ответил"),
    ("duration_seconds", "Длительность, сек"),
    ("lead_status", "Категория"),
    ("target_region", "Район"),
    ("budget", "Бюджет"),
    ("purpose", "Цель"),
    ("ai_summary", "AI-резюме"),
    ("follow_up_needed", "Follow-up"),
    ("follow_up_reason", "Причина follow-up"),
    ("manager_handoff_needed", "Передать брокеру"),
    ("lead_stage", "Этап"),
    ("manager_note", "Комментарий"),
    ("cost_usd", "Стоимость, $"),
]


def _csv_cell(value: object) -> str:
    text = "" if value is None else str(value)
    # Neutralise spreadsheet formula injection from caller-controlled text.
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


class TriggerCallRequest(BaseModel):
    phone_number: str = Field(examples=["+998901234567"], max_length=32)
    first_name: str | None = Field(default=None, max_length=100)
    campaign_id: UUID | None = None


class TriggerCallResponse(BaseModel):
    call_session_id: UUID
    contact_id: UUID
    provider_call_id: str
    status: str


@router.post("/trigger", response_model=TriggerCallResponse, status_code=status.HTTP_202_ACCEPTED)
async def trigger_call(
    body: TriggerCallRequest, tenant: CurrentTenant, session: DbSession, vapi: Vapi
) -> TriggerCallResponse:
    try:
        result = await TriggerCallUseCase(session, vapi).execute(
            tenant, TriggerCallCommand(body.phone_number, body.first_name, body.campaign_id)
        )
    except InvalidPhoneNumberError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except CampaignNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Campaign not found") from exc
    except TenantNotConfiguredError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except CallAlreadyInProgressError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "A call to this contact is in progress"
        ) from exc
    except CallPlacementError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return TriggerCallResponse(
        call_session_id=result.call_session_id,
        contact_id=result.contact_id,
        provider_call_id=result.provider_call_id,
        status=result.status,
    )


@router.get("")
async def list_calls(
    tenant: CurrentTenant,
    session: DbSession,
    call_status: CallStatusParam = None,
    lead_status: LeadStatusParam = None,
    lead_stage: LeadStage | None = None,
    direction: Literal["INBOUND", "OUTBOUND"] | None = None,
    campaign_id: UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    search: Annotated[str | None, Query(max_length=50)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> dict:
    f = CallFilter(
        call_status, lead_status, lead_stage, direction, campaign_id, since, until, search
    )
    items, total = await reporting.list_calls(session, tenant.id, f, limit, offset)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/export.csv")
async def export_calls(
    tenant: CurrentTenant,
    session: DbSession,
    lead_status: LeadStatusParam = None,
    lead_stage: LeadStage | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> StreamingResponse:
    f = CallFilter(lead_status=lead_status, lead_stage=lead_stage, since=since, until=until)

    async def rows():
        buf = io.StringIO()
        writer = csv.writer(buf)
        buf.write("\ufeff")  # BOM so Excel opens UTF-8 Cyrillic correctly
        writer.writerow([title for _, title in _CSV_COLUMNS])
        async for view in reporting.iter_calls(session, tenant.id, f):
            writer.writerow([_csv_cell(view.get(key)) for key, _ in _CSV_COLUMNS])
            if buf.tell() > 64_000:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        yield buf.getvalue()

    filename = f"calls-{tenant.slug}-{datetime.now(UTC):%Y%m%d}.csv"
    return StreamingResponse(
        rows(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.patch("/{call_id}/lead")
async def update_lead(
    call_id: UUID, body: LeadUpdate, tenant: CurrentTenant, session: DbSession
) -> dict:
    q = await session.scalar(
        select(QualificationModel).where(
            QualificationModel.call_session_id == call_id,
            QualificationModel.tenant_id == tenant.id,
        )
    )
    if q is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    if body.stage is not None:
        q.lead_stage = body.stage
        q.stage_updated_at = datetime.now(UTC)
    if body.note is not None:
        q.manager_note = body.note.strip() or None
    if tenant.crm_webhook_url:
        call = await session.get(CallSessionModel, call_id)
        contact = await session.get(ContactModel, call.contact_id)
        data = call_completed_payload(
            tenant=tenant, call=call, contact=contact, qualification=q, transcript=[], summary=None
        )
        data["qualification"]["manager_note"] = q.manager_note
        del data["transcript"], data["summary"]
        await enqueue_crm_event(
            session,
            tenant,
            LEAD_UPDATED,
            dedup_key=f"lead:{call_id}:{datetime.now(UTC).timestamp()}",
            data=data,
        )
    await session.commit()
    return {"lead_stage": q.lead_stage, "manager_note": q.manager_note}


@router.get("/{call_id}")
async def get_call(call_id: UUID, tenant: CurrentTenant, session: DbSession) -> dict:
    view = await reporting.get_call(session, tenant.id, call_id)
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Call not found")
    return view


@router.get("/{call_id}/recording", response_class=RedirectResponse)
async def get_recording(
    call_id: UUID, tenant: CurrentTenant, session: DbSession, vapi: Vapi
) -> RedirectResponse:
    """Redirects to a short-lived signed recording URL. Recordings live in Vapi's private
    storage, so the browser never gets a permanent link and never sees our Vapi key."""
    provider_id = await session.scalar(
        select(CallSessionModel.vapi_call_id).where(
            CallSessionModel.id == call_id, CallSessionModel.tenant_id == tenant.id
        )
    )
    if not provider_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recording not found")
    try:
        url = await vapi.recording_url(provider_id)
    except VoiceProviderError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Recording service unavailable") from exc
    if url is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recording not found")
    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})
