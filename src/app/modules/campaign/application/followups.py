"""AI-promised callbacks become queue items in a per-tenant FOLLOW_UP campaign, so the
regular dialer (window, concurrency, DNC, retries) places them at the agreed time."""

from datetime import UTC, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.campaign.infrastructure.models import CampaignContactModel, CampaignModel

FOLLOW_UP_TITLE = "Перезвоны по договорённости (AI)"
MAX_HORIZON = timedelta(days=30)


def parse_callback_at(value: object, tz_name: str, now: datetime) -> datetime | None:
    """Accepts the ISO-8601 local time the agent produces ("2026-10-14T18:00"); naive values
    are in the tenant's timezone. Returns None for past/unparseable/too-far times."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(tz_name))
    parsed = parsed.astimezone(UTC)
    if parsed < now - timedelta(minutes=5) or parsed > now + MAX_HORIZON:
        return None
    return max(parsed, now)


async def schedule_follow_up(
    session: AsyncSession, tenant_id: UUID, contact_id: UUID, at: datetime, tz_name: str
) -> UUID:
    campaign_id = await session.scalar(
        select(CampaignModel.id).where(
            CampaignModel.tenant_id == tenant_id, CampaignModel.type == "FOLLOW_UP"
        )
    )
    if campaign_id is None:
        campaign = CampaignModel(
            tenant_id=tenant_id,
            title=FOLLOW_UP_TITLE,
            type="FOLLOW_UP",
            status="RUNNING",
            timezone=tz_name,
            call_window_start=time(9, 0),
            call_window_end=time(21, 0),
            max_attempts=2,
            retry_delay_minutes=60,
        )
        session.add(campaign)
        await session.flush()
        campaign_id = campaign.id
    stmt = insert(CampaignContactModel).values(
        tenant_id=tenant_id, campaign_id=campaign_id, contact_id=contact_id, next_attempt_at=at
    )
    # A new promise replaces any earlier one for this contact.
    await session.execute(
        stmt.on_conflict_do_update(
            constraint="uq_campaign_contact",
            set_={"status": "QUEUED", "attempts": 0, "next_attempt_at": at, "last_error": None},
        )
    )
    # Re-open the campaign if the dialer marked it COMPLETED after the last callback.
    campaign = await session.get(CampaignModel, campaign_id)
    if campaign.status == "COMPLETED":
        campaign.status = "RUNNING"
    return campaign_id
