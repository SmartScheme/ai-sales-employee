from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_api_key
from app.modules.tenant.domain.entities import Tenant
from app.modules.tenant.infrastructure.models import TenantApiKeyModel, TenantModel


def to_entity(m: TenantModel) -> Tenant:
    return Tenant(
        id=m.id,
        name=m.name,
        slug=m.slug,
        is_active=m.is_active,
        vapi_assistant_id=m.vapi_assistant_id,
        vapi_phone_number_id=m.vapi_phone_number_id,
        telegram_chat_id=m.telegram_chat_id,
        crm_webhook_url=m.crm_webhook_url,
        max_concurrent_calls=m.max_concurrent_calls,
        vapi_outbound_assistant_id=m.vapi_outbound_assistant_id,
        settings=dict(m.settings or {}),
    )


async def get_tenant(session: AsyncSession, tenant_id: UUID) -> Tenant | None:
    model = await session.get(TenantModel, tenant_id)
    return to_entity(model) if model else None


async def get_tenant_by_api_key(session: AsyncSession, raw_key: str) -> Tenant | None:
    stmt = (
        select(TenantModel)
        .join(TenantApiKeyModel, TenantApiKeyModel.tenant_id == TenantModel.id)
        .where(
            TenantApiKeyModel.key_hash == hash_api_key(raw_key),
            TenantApiKeyModel.revoked_at.is_(None),
            TenantModel.is_active.is_(True),
        )
    )
    model = (await session.execute(stmt)).scalar_one_or_none()
    return to_entity(model) if model else None
