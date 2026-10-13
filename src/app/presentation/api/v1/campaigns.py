from datetime import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select

from app.modules.campaign.application.service import (
    CampaignNotFoundError,
    InvalidCampaignError,
    campaign_progress,
    enqueue_contacts,
    get_campaign,
    validate_campaign_settings,
)
from app.modules.campaign.domain.entities import ANONYMOUS_CALLER
from app.modules.campaign.infrastructure.models import (
    CampaignContactModel,
    CampaignModel,
    ContactModel,
)
from app.modules.reporting.application.queries import CallFilter, pilot_stats
from app.modules.tenant.domain.market import timezone_of
from app.modules.voice.infrastructure.models import CallSessionModel
from app.presentation.api.deps import CurrentTenant, DbSession

router = APIRouter(prefix="/campaigns", tags=["campaigns"])


class CampaignIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    type: Literal["REACTIVATION", "NEW_LEADS", "MISSED_CALL", "FOLLOW_UP"] = "REACTIVATION"
    timezone: str | None = None  # defaults to the tenant's market timezone
    call_window_start: time = time(10, 0)
    call_window_end: time = time(20, 0)
    max_attempts: int = 2
    retry_delay_minutes: int = 120


class EnqueueIn(BaseModel):
    contact_ids: list[UUID] | None = Field(default=None, max_length=5000)
    # "all" = every callable contact; "never_called" = contacts with no call yet
    audience: Literal["all", "never_called"] | None = None


class CampaignPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    call_window_start: time | None = None
    call_window_end: time | None = None
    max_attempts: int | None = None
    retry_delay_minutes: int | None = None


def _out(c: CampaignModel, progress: dict[str, int]) -> dict:
    total = sum(progress.values())
    done = sum(v for k, v in progress.items() if k in ("DONE", "FAILED", "SKIPPED"))
    return {
        "id": c.id,
        "title": c.title,
        "type": c.type,
        "status": c.status,
        "timezone": c.timezone,
        "call_window_start": c.call_window_start,
        "call_window_end": c.call_window_end,
        "max_attempts": c.max_attempts,
        "retry_delay_minutes": c.retry_delay_minutes,
        "created_at": c.created_at,
        "progress": {**progress, "total": total, "completed": done},
    }


async def _with_stats(session, tenant_id: UUID, c: CampaignModel) -> dict:
    progress = (await campaign_progress(session, [c.id]))[c.id]
    out = _out(c, progress)
    out["stats"] = await pilot_stats(session, tenant_id, CallFilter(campaign_id=c.id))
    return out


async def _load(session, tenant_id: UUID, campaign_id: UUID) -> CampaignModel:
    try:
        return await get_campaign(session, tenant_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Campaign not found") from exc


@router.post("", status_code=status.HTTP_201_CREATED)
async def create(body: CampaignIn, tenant: CurrentTenant, session: DbSession) -> dict:
    if body.timezone is None:
        body.timezone = timezone_of(tenant.settings)
    try:
        validate_campaign_settings(
            body.timezone,
            body.call_window_start,
            body.call_window_end,
            body.max_attempts,
            body.retry_delay_minutes,
        )
    except InvalidCampaignError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    c = CampaignModel(tenant_id=tenant.id, status="DRAFT", **body.model_dump())
    session.add(c)
    await session.commit()
    await session.refresh(c)
    return await _with_stats(session, tenant.id, c)


@router.get("")
async def list_(tenant: CurrentTenant, session: DbSession) -> list[dict]:
    rows = (
        await session.scalars(
            select(CampaignModel)
            .where(CampaignModel.tenant_id == tenant.id)
            .order_by(CampaignModel.created_at.desc())
        )
    ).all()
    return [await _with_stats(session, tenant.id, c) for c in rows]


@router.get("/{campaign_id}")
async def get(campaign_id: UUID, tenant: CurrentTenant, session: DbSession) -> dict:
    c = await _load(session, tenant.id, campaign_id)
    return await _with_stats(session, tenant.id, c)


@router.post("/{campaign_id}/contacts")
async def enqueue(
    campaign_id: UUID, body: EnqueueIn, tenant: CurrentTenant, session: DbSession
) -> dict:
    await _load(session, tenant.id, campaign_id)
    if body.contact_ids:
        ids = body.contact_ids
    elif body.audience:
        stmt = select(ContactModel.id).where(
            ContactModel.tenant_id == tenant.id,
            ContactModel.do_not_call.is_(False),
            ContactModel.phone_number != ANONYMOUS_CALLER,
        )
        if body.audience == "never_called":
            stmt = stmt.where(~exists().where(CallSessionModel.contact_id == ContactModel.id))
        ids = list((await session.scalars(stmt.limit(50_000))).all())
    else:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "contact_ids or audience")
    added = 0
    for start in range(0, len(ids), 5000):
        added += await enqueue_contacts(session, tenant.id, campaign_id, ids[start : start + 5000])
    await session.commit()
    return {"enqueued": added}


@router.get("/{campaign_id}/contacts")
async def queue(
    campaign_id: UUID,
    tenant: CurrentTenant,
    session: DbSession,
    status_filter: Annotated[
        Literal["QUEUED", "IN_PROGRESS", "DONE", "FAILED", "SKIPPED"] | None, Query(alias="status")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    await _load(session, tenant.id, campaign_id)
    stmt = (
        select(CampaignContactModel, ContactModel)
        .join(ContactModel, ContactModel.id == CampaignContactModel.contact_id)
        .where(
            CampaignContactModel.campaign_id == campaign_id,
            CampaignContactModel.tenant_id == tenant.id,
        )
    )
    if status_filter:
        stmt = stmt.where(CampaignContactModel.status == status_filter)
    total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = await session.execute(
        stmt.order_by(CampaignContactModel.updated_at.desc()).limit(limit).offset(offset)
    )
    return {
        "items": [
            {
                "contact_id": c.id,
                "phone_number": c.phone_number,
                "first_name": c.first_name,
                "status": i.status,
                "attempts": i.attempts,
                "last_outcome": i.last_outcome,
                "next_attempt_at": i.next_attempt_at,
                "last_call_session_id": i.last_call_session_id,
                "last_error": i.last_error,
                "updated_at": i.updated_at,
            }
            for i, c in rows
        ],
        "total": total,
    }


@router.patch("/{campaign_id}")
async def update(
    campaign_id: UUID, body: CampaignPatch, tenant: CurrentTenant, session: DbSession
) -> dict:
    c = await _load(session, tenant.id, campaign_id)
    for field_name, value in body.model_dump(exclude_unset=True).items():
        setattr(c, field_name, value)
    try:
        validate_campaign_settings(
            c.timezone,
            c.call_window_start,
            c.call_window_end,
            c.max_attempts,
            c.retry_delay_minutes,
        )
    except InvalidCampaignError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    await session.commit()
    return await _with_stats(session, tenant.id, c)


@router.post("/{campaign_id}/{action}")
async def control(
    campaign_id: UUID,
    action: Literal["start", "pause"],
    tenant: CurrentTenant,
    session: DbSession,
) -> dict:
    c = await _load(session, tenant.id, campaign_id)
    if action == "start":
        if not tenant.can_place_calls():
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Outbound calling is not configured for this tenant"
            )
        c.status = "RUNNING"
    else:
        c.status = "PAUSED"
    await session.commit()
    return await _with_stats(session, tenant.id, c)
