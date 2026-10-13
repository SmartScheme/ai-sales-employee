from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.modules.reporting.application import queries as reporting
from app.modules.reporting.application.queries import CallFilter
from app.modules.tenant.domain.market import timezone_of
from app.presentation.api.deps import CurrentTenant, DbSession

router = APIRouter(prefix="/stats", tags=["reporting"])


@router.get("")
async def get_stats(
    tenant: CurrentTenant,
    session: DbSession,
    campaign_id: UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    days: Annotated[int, Query(ge=1, le=90)] = 14,
) -> dict:
    f = CallFilter(campaign_id=campaign_id, since=since, until=until)
    tz = timezone_of(tenant.settings)
    return {
        "summary": await reporting.pilot_stats(session, tenant.id, f),
        "daily": await reporting.daily_series(session, tenant.id, days, tz),
    }
