from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.modules.campaign.infrastructure.models import ContactModel
from app.modules.qualification.infrastructure.models import QualificationModel
from app.modules.voice.infrastructure.models import CallSessionModel
from app.presentation.api.deps import CurrentTenant, DbSession

router = APIRouter(prefix="/leads", tags=["leads"])


class LeadOut(BaseModel):
    qualification_id: UUID
    call_session_id: UUID
    phone_number: str
    first_name: str | None
    lead_status: str
    is_relevant: bool
    target_region: str | None
    budget: str | None
    purpose: str | None
    ai_summary: str | None
    follow_up_needed: bool
    follow_up_reason: str | None
    manager_handoff_needed: bool
    recording_url: str | None
    duration_seconds: int
    transcript: list[dict] | None = None
    created_at: datetime


@router.get("", response_model=list[LeadOut])
async def list_leads(
    tenant: CurrentTenant,
    session: DbSession,
    lead_status: Literal["HOT", "WARM", "COLD", "NOT_INTERESTED"] | None = None,
    include_transcript: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[
        datetime | None, Query(description="Cursor: created_at of the last item")
    ] = None,
) -> list[LeadOut]:
    stmt = (
        select(QualificationModel, CallSessionModel, ContactModel)
        .join(CallSessionModel, CallSessionModel.id == QualificationModel.call_session_id)
        .join(ContactModel, ContactModel.id == CallSessionModel.contact_id)
        .where(QualificationModel.tenant_id == tenant.id)
        .order_by(QualificationModel.created_at.desc())
        .limit(limit)
    )
    if lead_status:
        stmt = stmt.where(QualificationModel.lead_status == lead_status)
    if before:
        stmt = stmt.where(QualificationModel.created_at < before)
    rows = (await session.execute(stmt)).all()
    return [
        LeadOut(
            qualification_id=q.id,
            call_session_id=c.id,
            phone_number=c.phone_number,
            first_name=ct.first_name,
            lead_status=q.lead_status,
            is_relevant=q.is_relevant,
            target_region=q.target_region,
            budget=q.budget,
            purpose=q.purpose,
            ai_summary=q.ai_summary,
            follow_up_needed=q.follow_up_needed,
            follow_up_reason=q.follow_up_reason,
            manager_handoff_needed=q.manager_handoff_needed,
            recording_url=c.recording_url,
            duration_seconds=c.duration_seconds,
            transcript=q.transcript if include_transcript else None,
            created_at=q.created_at,
        )
        for q, c, ct in rows
    ]
