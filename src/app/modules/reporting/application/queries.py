"""Read models for dashboards and pilot reporting (query side; no domain rules here)."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.campaign.infrastructure.models import ContactModel
from app.modules.qualification.infrastructure.models import QualificationModel
from app.modules.voice.infrastructure.models import CallSessionModel


@dataclass(frozen=True)
class CallFilter:
    call_status: str | None = None
    lead_status: str | None = None
    lead_stage: str | None = None
    direction: str | None = None
    campaign_id: UUID | None = None
    since: datetime | None = None
    until: datetime | None = None
    search: str | None = None


def _base(tenant_id: UUID) -> Select:
    return (
        select(CallSessionModel, QualificationModel, ContactModel)
        .join(ContactModel, ContactModel.id == CallSessionModel.contact_id)
        .outerjoin(QualificationModel, QualificationModel.call_session_id == CallSessionModel.id)
        .where(CallSessionModel.tenant_id == tenant_id)
    )


def _apply(stmt: Select, f: CallFilter) -> Select:
    if f.call_status:
        stmt = stmt.where(CallSessionModel.call_status == f.call_status)
    if f.lead_status:
        stmt = stmt.where(QualificationModel.lead_status == f.lead_status)
    if f.lead_stage:
        stmt = stmt.where(QualificationModel.lead_stage == f.lead_stage)
    if f.direction:
        stmt = stmt.where(CallSessionModel.direction == f.direction)
    if f.campaign_id:
        stmt = stmt.where(CallSessionModel.campaign_id == f.campaign_id)
    if f.since:
        stmt = stmt.where(CallSessionModel.created_at >= f.since)
    if f.until:
        stmt = stmt.where(CallSessionModel.created_at < f.until)
    if f.search:
        like = f"%{f.search.strip()[:50]}%"
        stmt = stmt.where(
            CallSessionModel.phone_number.ilike(like) | ContactModel.first_name.ilike(like)
        )
    return stmt


def call_view(
    call: CallSessionModel,
    q: QualificationModel | None,
    contact: ContactModel,
    with_transcript: bool = False,
) -> dict:
    view = {
        "id": call.id,
        "created_at": call.created_at,
        "ended_at": call.ended_at,
        "direction": call.direction,
        "phone_number": call.phone_number,
        "contact_id": contact.id,
        "first_name": contact.first_name,
        "campaign_id": call.campaign_id,
        "call_status": call.call_status,
        "ended_reason": call.ended_reason,
        "is_answered": call.is_answered,
        "duration_seconds": call.duration_seconds,
        "cost_usd": float(call.cost_usd) if call.cost_usd is not None else None,
        "recording_url": call.recording_url,
        "error_message": call.error_message,
        "agent_actions": call.agent_actions or [],
        "lead_status": q.lead_status if q else None,
        "is_relevant": q.is_relevant if q else None,
        "target_region": q.target_region if q else None,
        "budget": q.budget if q else None,
        "purpose": q.purpose if q else None,
        "ai_summary": q.ai_summary if q else None,
        "follow_up_needed": q.follow_up_needed if q else False,
        "follow_up_reason": q.follow_up_reason if q else None,
        "manager_handoff_needed": q.manager_handoff_needed if q else False,
        "manager_handoff_reason": q.manager_handoff_reason if q else None,
        "lead_stage": q.lead_stage if q else None,
        "property_type": q.property_type if q else None,
        "timeline": q.timeline if q else None,
        "customer_mood": q.customer_mood if q else None,
        "objections": (q.objections or []) if q else [],
        "next_step": q.next_step if q else None,
        "ai_score": q.ai_score if q else None,
        "manager_note": q.manager_note if q else None,
    }
    if with_transcript:
        view["transcript"] = q.transcript if q else []
        view["raw_extraction"] = q.raw_extraction if q else None
    return view


async def list_calls(
    session: AsyncSession, tenant_id: UUID, f: CallFilter, limit: int, offset: int
) -> tuple[list[dict], int]:
    stmt = _apply(_base(tenant_id), f)
    total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        await session.execute(
            stmt.order_by(CallSessionModel.created_at.desc()).limit(limit).offset(offset)
        )
    ).all()
    return [call_view(c, q, ct) for c, q, ct in rows], total


async def get_call(session: AsyncSession, tenant_id: UUID, call_id: UUID) -> dict | None:
    row = (await session.execute(_base(tenant_id).where(CallSessionModel.id == call_id))).first()
    return call_view(*row, with_transcript=True) if row else None


def _ratio(num: float, den: float) -> float | None:
    return round(num / den, 4) if den else None


async def pilot_stats(session: AsyncSession, tenant_id: UUID, f: CallFilter) -> dict:
    """Pilot KPIs: contact rate, qualification rate, hot ratio, unit costs."""
    c, q = CallSessionModel, QualificationModel
    lead = q.lead_status
    stmt = _apply(
        select(
            func.count(c.id).label("total"),
            func.count(c.id).filter(c.is_answered).label("answered"),
            func.count(c.id)
            .filter(c.call_status.in_(["NO_ANSWER", "BUSY", "VOICEMAIL"]))
            .label("not_reached"),
            func.count(c.id).filter(c.call_status == "FAILED").label("failed"),
            func.count(q.id).filter(q.is_relevant).label("relevant"),
            func.count(q.id).filter(lead.in_(["HOT", "WARM"])).label("qualified"),
            func.count(q.id).filter(lead == "HOT").label("hot"),
            func.count(q.id).filter(lead == "WARM").label("warm"),
            func.count(q.id).filter(lead == "COLD").label("cold"),
            func.count(q.id).filter(lead == "NOT_INTERESTED").label("not_interested"),
            func.count(q.id).filter(q.manager_handoff_needed).label("handoffs"),
            func.count(q.id).filter(q.follow_up_needed).label("follow_ups"),
            func.coalesce(func.sum(c.cost_usd), 0).label("cost"),
            func.coalesce(func.sum(c.duration_seconds), 0).label("seconds"),
            func.avg(case((c.is_answered, c.duration_seconds))).label("avg_answered_seconds"),
            func.avg(q.ai_score).label("avg_ai_score"),
        )
        .select_from(c)
        .join(ContactModel, ContactModel.id == c.contact_id)
        .outerjoin(q, and_(q.call_session_id == c.id))
        .where(c.tenant_id == tenant_id),
        f,
    )
    r = (await session.execute(stmt)).one()._mapping
    cost = float(r["cost"])
    return {
        "calls_total": r["total"],
        "answered": r["answered"],
        "not_reached": r["not_reached"],
        "failed": r["failed"],
        "relevant": r["relevant"],
        "qualified": r["qualified"],
        "hot": r["hot"],
        "warm": r["warm"],
        "cold": r["cold"],
        "not_interested": r["not_interested"],
        "manager_handoffs": r["handoffs"],
        "follow_ups": r["follow_ups"],
        "contact_rate": _ratio(r["answered"], r["total"]),
        "relevance_rate": _ratio(r["relevant"], r["answered"]),
        "qualification_rate": _ratio(r["qualified"], r["answered"]),
        "hot_ratio": _ratio(r["hot"], r["answered"]),
        "total_cost_usd": round(cost, 4),
        "total_minutes": round(float(r["seconds"]) / 60, 1),
        "avg_answered_duration_seconds": round(float(r["avg_answered_seconds"] or 0), 1),
        "avg_ai_score": round(float(r["avg_ai_score"]), 1) if r["avg_ai_score"] else None,
        "cost_per_call_usd": _ratio(cost, r["total"]),
        "cost_per_answered_usd": _ratio(cost, r["answered"]),
        "cost_per_qualified_usd": _ratio(cost, r["qualified"]),
        "cost_per_hot_usd": _ratio(cost, r["hot"]),
    }


async def daily_series(session: AsyncSession, tenant_id: UUID, days: int, tz: str) -> list[dict]:
    c, q = CallSessionModel, QualificationModel
    day = func.date_trunc("day", func.timezone(tz, c.created_at)).label("day")
    stmt = (
        select(
            day,
            func.count(c.id).label("calls"),
            func.count(c.id).filter(c.is_answered).label("answered"),
            func.count(q.id).filter(q.lead_status == "HOT").label("hot"),
        )
        .outerjoin(q, q.call_session_id == c.id)
        .where(
            c.tenant_id == tenant_id,
            c.created_at >= func.now() - func.make_interval(0, 0, 0, days),
        )
        .group_by(day)
        .order_by(day)
    )
    return [
        {"day": r.day.date().isoformat(), "calls": r.calls, "answered": r.answered, "hot": r.hot}
        for r in (await session.execute(stmt)).all()
    ]


async def iter_calls(session: AsyncSession, tenant_id: UUID, f: CallFilter, cap: int = 50_000):
    """All matching calls (newest first) for exports, streamed in pages."""
    page, offset = 1000, 0
    while offset < cap:
        rows = (
            await session.execute(
                _apply(_base(tenant_id), f)
                .order_by(CallSessionModel.created_at.desc())
                .limit(page)
                .offset(offset)
            )
        ).all()
        for c, q, ct in rows:
            yield call_view(c, q, ct)
        if len(rows) < page:
            return
        offset += page
