from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.voice.domain.entities import CallStatus
from app.modules.voice.infrastructure.models import CallSessionModel

ACTIVE_STATUSES = [CallStatus.INITIATED, CallStatus.RINGING, CallStatus.ANSWERED]
# Longer than max call duration (5 min) + ringing; after this a call without a report is stale.
STALE_AFTER = timedelta(minutes=15)


async def count_active_calls(session: AsyncSession, tenant_id: UUID) -> int:
    return (
        await session.scalar(
            select(func.count()).where(
                CallSessionModel.tenant_id == tenant_id,
                CallSessionModel.call_status.in_(ACTIVE_STATUSES),
                CallSessionModel.created_at > datetime.now(UTC) - STALE_AFTER,
            )
        )
        or 0
    )
