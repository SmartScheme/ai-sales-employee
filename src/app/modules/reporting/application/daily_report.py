"""Once-a-day Telegram digest per tenant (local time, default 20:00)."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.notification.application.outbox import enqueue
from app.modules.notification.domain.events import OutboxEventType
from app.modules.notification.infrastructure.models import OutboxEventModel
from app.modules.reporting.application.queries import CallFilter, pilot_stats
from app.modules.tenant.domain.market import timezone_of
from app.modules.tenant.infrastructure.models import TenantModel

DEFAULT_HOUR = 20


async def enqueue_due_daily_reports(
    session_factory: async_sessionmaker[AsyncSession], now_utc: datetime
) -> int:
    queued = 0
    async with session_factory() as s:
        tenants = (
            await s.scalars(
                select(TenantModel).where(
                    TenantModel.is_active.is_(True), TenantModel.telegram_chat_id.is_not(None)
                )
            )
        ).all()
        for t in tenants:
            cfg = t.settings or {}
            if cfg.get("daily_report") is False:
                continue
            tz = ZoneInfo(timezone_of(cfg))
            local = now_utc.astimezone(tz)
            if local.hour < int(cfg.get("daily_report_hour", DEFAULT_HOUR)):
                continue
            key = f"daily:{t.id}:{local.date().isoformat()}"
            if await s.scalar(select(OutboxEventModel.id).where(OutboxEventModel.dedup_key == key)):
                continue
            day_start = datetime.combine(local.date(), time.min, tz)
            stats = await pilot_stats(
                s, t.id, CallFilter(since=day_start, until=day_start + timedelta(days=1))
            )
            await enqueue(
                s,
                tenant_id=t.id,
                event_type=OutboxEventType.DAILY_REPORT,
                dedup_key=key,
                payload={
                    "chat_id": t.telegram_chat_id,
                    "tenant_name": t.name,
                    "date": local.strftime("%d.%m.%Y"),
                    **stats,
                },
            )
            queued += 1
        await s.commit()
    return queued
