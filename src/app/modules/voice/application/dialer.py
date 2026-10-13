"""Campaign dialer: turns queued campaign contacts into outbound calls, within limits.

Run as a single instance (the worker takes a Postgres advisory lock as leader election).
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.campaign.application.outcomes import record_call_outcome
from app.modules.campaign.domain.entities import InvalidPhoneNumberError
from app.modules.campaign.domain.policies import CallingWindow
from app.modules.campaign.infrastructure.models import (
    CampaignContactModel,
    CampaignModel,
    ContactModel,
)
from app.modules.reporting.application.daily_report import enqueue_due_daily_reports
from app.modules.tenant.application.queries import get_tenant
from app.modules.tenant.domain.entities import Tenant
from app.modules.tenant.domain.errors import TenantNotConfiguredError
from app.modules.voice.application.queries import ACTIVE_STATUSES, STALE_AFTER, count_active_calls
from app.modules.voice.application.trigger_call import (
    CallAlreadyInProgressError,
    CallPlacementError,
    TriggerCallCommand,
    TriggerCallUseCase,
)
from app.modules.voice.domain.entities import CallStatus
from app.modules.voice.infrastructure.models import CallSessionModel
from app.modules.voice.infrastructure.vapi_client import VapiClient

logger = logging.getLogger(__name__)

_ORPHAN_AFTER = STALE_AFTER + timedelta(minutes=5)
_BUSY_REQUEUE = timedelta(minutes=5)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class CampaignDialer:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        vapi: VapiClient,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._sf = session_factory
        self._vapi = vapi
        self._now = clock

    async def tick(self) -> int:
        """One scheduling pass. Returns the number of calls placed."""
        await self.reap_stale_calls()
        placed = 0
        async with self._sf() as s:
            campaigns = (
                await s.scalars(select(CampaignModel).where(CampaignModel.status == "RUNNING"))
            ).all()
        for campaign in campaigns:
            window = CallingWindow(
                campaign.call_window_start, campaign.call_window_end, campaign.timezone
            )
            if window.is_open(self._now()):
                placed += await self._dispatch(campaign)
        await self._complete_finished_campaigns()
        # The dialer is the platform's single scheduled process, so it also owns digests.
        await enqueue_due_daily_reports(self._sf, self._now())
        return placed

    async def _dispatch(self, campaign: CampaignModel) -> int:
        async with self._sf() as s:
            tenant = await get_tenant(s, campaign.tenant_id)
            if tenant is None or not tenant.can_place_calls():
                return 0
            slots = tenant.max_concurrent_calls - await count_active_calls(s, tenant.id)
            if slots <= 0:
                return 0
            items = (
                await s.scalars(
                    select(CampaignContactModel)
                    .where(
                        CampaignContactModel.campaign_id == campaign.id,
                        CampaignContactModel.status == "QUEUED",
                        CampaignContactModel.next_attempt_at <= self._now(),
                    )
                    .order_by(CampaignContactModel.next_attempt_at)
                    .limit(slots)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for item in items:
                item.status = "IN_PROGRESS"
                item.attempts += 1
            claimed = [(i.id, i.contact_id) for i in items]
            await s.commit()

        placed = 0
        for item_id, contact_id in claimed:
            placed += await self._place(tenant, campaign, item_id, contact_id)
        return placed

    async def _place(
        self, tenant: Tenant, campaign: CampaignModel, item_id: UUID, contact_id: UUID
    ) -> int:
        async with self._sf() as s:
            contact = await s.get(ContactModel, contact_id)
            if contact is None or contact.do_not_call:
                await self._set_item(s, item_id, status="SKIPPED", last_outcome="DO_NOT_CALL")
                return 0
            try:
                result = await TriggerCallUseCase(s, self._vapi).execute(
                    tenant,
                    TriggerCallCommand(contact.phone_number, contact.first_name, campaign.id),
                )
            except InvalidPhoneNumberError as exc:
                await self._set_item(s, item_id, status="FAILED", last_error=str(exc))
                return 0
            except (CallAlreadyInProgressError, TenantNotConfiguredError) as exc:
                # Not this attempt's fault: put it back without consuming an attempt.
                await s.rollback()
                await s.execute(
                    update(CampaignContactModel)
                    .where(CampaignContactModel.id == item_id)
                    .values(
                        status="QUEUED",
                        attempts=CampaignContactModel.attempts - 1,
                        next_attempt_at=self._now() + _BUSY_REQUEUE,
                        last_error=exc.__class__.__name__,
                    )
                )
                await s.commit()
                return 0
            except CallPlacementError as exc:
                # TriggerCall already stored a FAILED session; apply the retry policy.
                await s.rollback()
                await self._set_item(s, item_id, last_error=str(exc)[:500])
                await record_call_outcome(
                    s,
                    call_session_id=exc.call_session_id,
                    campaign_id=campaign.id,
                    contact_id=contact_id,
                    call_status=CallStatus.FAILED,
                    lead_category=None,
                    asked_not_to_call=False,
                    now=self._now(),
                )
                await s.commit()
                return 0
            await self._set_item(s, item_id, last_call_session_id=result.call_session_id)
            return 1

    @staticmethod
    async def _set_item(s: AsyncSession, item_id: UUID, **values) -> None:
        await s.execute(
            update(CampaignContactModel).where(CampaignContactModel.id == item_id).values(**values)
        )
        await s.commit()

    async def reap_stale_calls(self) -> int:
        """Close calls whose end-of-call webhook never arrived, so concurrency slots and
        queue items are released. A late report is still processed (ended_at stays NULL)."""
        cutoff = self._now() - STALE_AFTER
        async with self._sf() as s, s.begin():
            stale = (
                await s.execute(
                    update(CallSessionModel)
                    .where(
                        CallSessionModel.call_status.in_(ACTIVE_STATUSES),
                        CallSessionModel.created_at < cutoff,
                    )
                    .values(
                        call_status=CallStatus.FAILED,
                        error_message="No end-of-call report received in time",
                    )
                    .returning(
                        CallSessionModel.id,
                        CallSessionModel.campaign_id,
                        CallSessionModel.contact_id,
                    )
                )
            ).all()
            for call_id, campaign_id, contact_id in stale:
                logger.warning("call_reaped call=%s", call_id)
                await record_call_outcome(
                    s,
                    call_session_id=call_id,
                    campaign_id=campaign_id,
                    contact_id=contact_id,
                    call_status=CallStatus.FAILED,
                    lead_category=None,
                    asked_not_to_call=False,
                    now=self._now(),
                )
            # Items claimed by a dialer that crashed before placing the call.
            has_live_call = exists().where(
                and_(
                    CallSessionModel.campaign_id == CampaignContactModel.campaign_id,
                    CallSessionModel.contact_id == CampaignContactModel.contact_id,
                    CallSessionModel.call_status.in_(ACTIVE_STATUSES),
                )
            )
            await s.execute(
                update(CampaignContactModel)
                .where(
                    CampaignContactModel.status == "IN_PROGRESS",
                    CampaignContactModel.updated_at < self._now() - _ORPHAN_AFTER,
                    ~has_live_call,
                )
                .values(status="QUEUED", next_attempt_at=self._now())
            )
        return len(stale)

    async def _complete_finished_campaigns(self) -> None:
        pending = exists().where(
            CampaignContactModel.campaign_id == CampaignModel.id,
            CampaignContactModel.status.in_(["QUEUED", "IN_PROGRESS"]),
        )
        async with self._sf() as s, s.begin():
            await s.execute(
                update(CampaignModel)
                .where(CampaignModel.status == "RUNNING", ~pending)
                .values(status="COMPLETED")
            )
