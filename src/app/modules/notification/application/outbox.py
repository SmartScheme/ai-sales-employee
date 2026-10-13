from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notification.domain.events import OutboxEventType
from app.modules.notification.infrastructure.models import OutboxEventModel


async def enqueue(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    event_type: OutboxEventType,
    dedup_key: str,
    payload: dict,
) -> None:
    """Add an event in the caller's transaction. Duplicate dedup_keys are silently ignored."""
    stmt = (
        insert(OutboxEventModel)
        .values(tenant_id=tenant_id, event_type=event_type, dedup_key=dedup_key, payload=payload)
        .on_conflict_do_nothing(index_elements=["dedup_key"])
    )
    await session.execute(stmt)
