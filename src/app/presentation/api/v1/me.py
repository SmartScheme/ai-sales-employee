from fastapi import APIRouter, HTTPException, status

from app.core.config import get_settings
from app.presentation.api.deps import CurrentTenant

router = APIRouter(tags=["tenant"])


@router.get("/me")
async def me(tenant: CurrentTenant) -> dict:
    return {
        "id": tenant.id,
        "name": tenant.name,
        "slug": tenant.slug,
        "inbound_ready": bool(tenant.vapi_assistant_id and tenant.vapi_phone_number_id),
        "outbound_ready": tenant.can_place_calls(),
        "telegram_connected": bool(tenant.telegram_chat_id),
        "crm_connected": bool(tenant.crm_webhook_url),
        "max_concurrent_calls": tenant.max_concurrent_calls,
    }


@router.get("/web-call")
async def web_call_config(tenant: CurrentTenant) -> dict:
    """Config for an in-browser call to this tenant's assistant (Vapi Web SDK)."""
    public_key = get_settings().vapi_public_key
    if not public_key or not tenant.vapi_assistant_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Web calls are not configured")
    return {
        "public_key": public_key,
        "assistant_id": tenant.vapi_assistant_id,
        "outbound_assistant_id": tenant.outbound_assistant_id,
    }
