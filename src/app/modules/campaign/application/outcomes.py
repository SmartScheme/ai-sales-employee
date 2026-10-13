from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.campaign.domain.policies import RetryPolicy
from app.modules.campaign.infrastructure.models import (
    CampaignContactModel,
    CampaignModel,
    ContactModel,
)


async def record_call_outcome(
    session: AsyncSession,
    *,
    call_session_id: UUID,
    campaign_id: UUID | None,
    contact_id: UUID,
    call_status: str,
    lead_category: str | None,
    asked_not_to_call: bool,
    now: datetime,
) -> None:
    """Advance the contact's campaign queue item. Runs inside the caller's transaction."""
    if asked_not_to_call:
        await session.execute(
            update(ContactModel).where(ContactModel.id == contact_id).values(do_not_call=True)
        )
    if campaign_id is None:
        return

    item = await session.scalar(
        select(CampaignContactModel)
        .where(
            CampaignContactModel.campaign_id == campaign_id,
            CampaignContactModel.contact_id == contact_id,
            CampaignContactModel.status == "IN_PROGRESS",
        )
        .with_for_update()
    )
    if item is None:
        return  # manual call, or item already advanced by the stale-call reaper
    campaign = await session.get(CampaignModel, campaign_id)
    policy = RetryPolicy(
        max_attempts=campaign.max_attempts if campaign else 1,
        retry_delay=timedelta(minutes=campaign.retry_delay_minutes if campaign else 0),
    )

    item.last_call_session_id = call_session_id
    item.last_outcome = lead_category or call_status
    retry_at = None if asked_not_to_call else policy.next_attempt(call_status, item.attempts, now)
    if retry_at is not None:
        item.status = "QUEUED"
        item.next_attempt_at = retry_at
    else:
        item.status = "FAILED" if call_status == "FAILED" else "DONE"
