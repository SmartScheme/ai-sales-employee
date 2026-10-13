from datetime import time
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.modules.campaign.application.service import (
    CampaignNotFoundError,
    InvalidCampaignError,
    campaign_progress,
    enqueue_contacts,
    get_campaign,
    validate_campaign_settings,
)
from app.modules.campaign.infrastructure.models import CampaignModel
from app.presentation.api.deps import CurrentTenant, DbSession

router = APIRouter(prefix="/campaigns", tags=["campaigns"])


class CampaignIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    type: Literal["REACTIVATION", "NEW_LEADS", "MISSED_CALL", "FOLLOW_UP"] = "REACTIVATION"
    timezone: str = "Asia/Tashkent"
    call_window_start: time = time(10, 0)
    call_window_end: time = time(20, 0)
    max_attempts: int = 2
    retry_delay_minutes: int = 120


class EnqueueIn(BaseModel):
    contact_ids: list[UUID] = Field(min_length=1, max_length=5000)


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


async def _load(session, tenant_id: UUID, campaign_id: UUID) -> CampaignModel:
    try:
        return await get_campaign(session, tenant_id, campaign_id)
    except CampaignNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Campaign not found") from exc


@router.post("", status_code=status.HTTP_201_CREATED)
async def create(body: CampaignIn, tenant: CurrentTenant, session: DbSession) -> dict:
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
    return _out(c, {})


@router.get("")
async def list_(tenant: CurrentTenant, session: DbSession) -> list[dict]:
    rows = (
        await session.scalars(
            select(CampaignModel)
            .where(CampaignModel.tenant_id == tenant.id)
            .order_by(CampaignModel.created_at.desc())
        )
    ).all()
    progress = await campaign_progress(session, [c.id for c in rows]) if rows else {}
    return [_out(c, progress.get(c.id, {})) for c in rows]


@router.get("/{campaign_id}")
async def get(campaign_id: UUID, tenant: CurrentTenant, session: DbSession) -> dict:
    c = await _load(session, tenant.id, campaign_id)
    return _out(c, (await campaign_progress(session, [c.id]))[c.id])


@router.post("/{campaign_id}/contacts")
async def enqueue(
    campaign_id: UUID, body: EnqueueIn, tenant: CurrentTenant, session: DbSession
) -> dict:
    await _load(session, tenant.id, campaign_id)
    added = await enqueue_contacts(session, tenant.id, campaign_id, body.contact_ids)
    await session.commit()
    return {"enqueued": added}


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
    return _out(c, (await campaign_progress(session, [c.id]))[c.id])
