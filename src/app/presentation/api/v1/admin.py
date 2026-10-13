"""Platform-operator API (SHIROKOV DEUS staff): onboard agencies and manage their keys."""

import secrets
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.security import constant_time_equals, generate_api_key, hash_api_key
from app.modules.identity.application.service import EmailTakenError, create_user
from app.modules.identity.domain.passwords import WeakPasswordError
from app.modules.notification.domain.events import PermanentDeliveryError
from app.modules.notification.infrastructure.crm_webhook import CrmWebhookClient
from app.modules.tenant.domain.validation import validate_outbound_webhook_url
from app.modules.tenant.infrastructure.models import TenantApiKeyModel, TenantModel
from app.presentation.api.deps import DbSession


def require_admin(x_admin_key: Annotated[str | None, Header()] = None) -> None:
    configured = get_settings().admin_api_key
    if configured is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")  # admin API disabled
    if not x_admin_key or not constant_time_equals(x_admin_key, configured.get_secret_value()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid admin key")


router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


class TenantConfig(BaseModel):
    vapi_assistant_id: str | None = Field(default=None, max_length=100)
    vapi_phone_number_id: str | None = Field(default=None, max_length=100)
    vapi_outbound_assistant_id: str | None = Field(default=None, max_length=100)
    telegram_chat_id: str | None = Field(default=None, max_length=100)
    crm_webhook_url: str | None = Field(default=None, max_length=500)
    max_concurrent_calls: int | None = Field(default=None, ge=1, le=50)
    settings: dict[str, Any] | None = None
    is_active: bool | None = None

    @field_validator("crm_webhook_url")
    @classmethod
    def _safe_url(cls, v: str | None) -> str | None:
        return validate_outbound_webhook_url(v) if v else v


class TenantCreate(TenantConfig):
    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,98}$")


def _out(t: TenantModel) -> dict:
    return {
        "id": t.id,
        "name": t.name,
        "slug": t.slug,
        "is_active": t.is_active,
        "vapi_assistant_id": t.vapi_assistant_id,
        "vapi_phone_number_id": t.vapi_phone_number_id,
        "vapi_outbound_assistant_id": t.vapi_outbound_assistant_id,
        "telegram_chat_id": t.telegram_chat_id,
        "crm_webhook_url": t.crm_webhook_url,
        "crm_webhook_secret": t.crm_webhook_secret,
        "max_concurrent_calls": t.max_concurrent_calls,
        "settings": t.settings,
        "created_at": t.created_at,
    }


async def _issue_key(session, tenant_id: UUID, label: str) -> str:
    raw = generate_api_key()
    session.add(TenantApiKeyModel(tenant_id=tenant_id, key_hash=hash_api_key(raw), label=label))
    return raw


@router.post("/tenants", status_code=status.HTTP_201_CREATED)
async def create_tenant(body: TenantCreate, session: DbSession) -> dict:
    t = TenantModel(**body.model_dump(exclude_none=True))
    if t.crm_webhook_url:
        t.crm_webhook_secret = "whsec_" + secrets.token_urlsafe(32)
    session.add(t)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "Slug already exists") from exc
    raw = await _issue_key(session, t.id, "initial")
    await session.commit()
    await session.refresh(t)
    return {"tenant": _out(t), "api_key": raw}


@router.get("/tenants")
async def list_tenants(session: DbSession) -> list[dict]:
    rows = await session.scalars(select(TenantModel).order_by(TenantModel.created_at))
    return [_out(t) for t in rows]


@router.patch("/tenants/{tenant_id}")
async def update_tenant(tenant_id: UUID, body: TenantConfig, session: DbSession) -> dict:
    t = await session.get(TenantModel, tenant_id)
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(t, field, value)
    if t.crm_webhook_url and not t.crm_webhook_secret:
        t.crm_webhook_secret = "whsec_" + secrets.token_urlsafe(32)
    await session.commit()
    await session.refresh(t)
    return _out(t)


@router.post("/tenants/{tenant_id}/crm-webhook/rotate-secret")
async def rotate_crm_secret(tenant_id: UUID, session: DbSession) -> dict:
    t = await session.get(TenantModel, tenant_id)
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found")
    t.crm_webhook_secret = "whsec_" + secrets.token_urlsafe(32)
    await session.commit()
    return {"crm_webhook_secret": t.crm_webhook_secret}


@router.post("/tenants/{tenant_id}/crm-webhook/test")
async def test_crm_webhook(tenant_id: UUID, request: Request, session: DbSession) -> dict:
    """Sends a signed sample `call.completed` right now and reports the CRM's answer."""
    t = await session.get(TenantModel, tenant_id)
    if t is None or not t.crm_webhook_url:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant has no CRM webhook")
    sample = {
        "event_id": str(uuid4()),
        "event": "call.completed",
        "version": 1,
        "test": True,
        "occurred_at": datetime.now(UTC).isoformat(),
        "tenant": {"id": str(t.id), "slug": t.slug},
        "call": {
            "id": str(uuid4()),
            "direction": "OUTBOUND",
            "status": "COMPLETED",
            "is_answered": True,
            "duration_seconds": 95,
        },
        "contact": {
            "phone_number": "+998900000000",
            "first_name": "Тест",
            "crm_external_id": "TEST-1",
        },
        "qualification": {
            "category": "HOT",
            "is_relevant": True,
            "target_region": "Юнусабад",
            "budget": "100 000 $",
            "purpose": "OWN_USE",
            "follow_up_needed": False,
            "manager_handoff_needed": True,
        },
        "summary": "Тестовое событие от AI Sales Employee.",
        "transcript": [],
    }
    client = CrmWebhookClient(request.app.state.http)
    try:
        code = await client.post(
            t.crm_webhook_url, sample, sample["event_id"], t.crm_webhook_secret
        )
    except (PermanentDeliveryError, httpx.HTTPError) as exc:
        return {"delivered": False, "error": str(exc)[:300]}
    return {"delivered": True, "status_code": code}


@router.post("/tenants/{tenant_id}/api-keys", status_code=status.HTTP_201_CREATED)
async def create_api_key(tenant_id: UUID, session: DbSession, label: str = "rotated") -> dict:
    if await session.get(TenantModel, tenant_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found")
    raw = await _issue_key(session, tenant_id, label[:100])
    await session.commit()
    return {"api_key": raw}


@router.get("/tenants/{tenant_id}/api-keys")
async def list_api_keys(tenant_id: UUID, session: DbSession) -> list[dict]:
    rows = await session.scalars(
        select(TenantApiKeyModel).where(TenantApiKeyModel.tenant_id == tenant_id)
    )
    return [
        {"id": k.id, "label": k.label, "created_at": k.created_at, "revoked_at": k.revoked_at}
        for k in rows
    ]


@router.delete("/tenants/{tenant_id}/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(tenant_id: UUID, key_id: UUID, session: DbSession) -> None:
    key = await session.scalar(
        select(TenantApiKeyModel).where(
            TenantApiKeyModel.id == key_id, TenantApiKeyModel.tenant_id == tenant_id
        )
    )
    if key is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Key not found")
    key.revoked_at = key.revoked_at or datetime.now(UTC)
    await session.commit()


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    full_name: str | None = Field(default=None, max_length=200)
    role: str = Field(default="manager", pattern=r"^(owner|manager)$")
    password: str | None = Field(default=None, max_length=200)


@router.post("/tenants/{tenant_id}/users", status_code=status.HTTP_201_CREATED)
async def create_tenant_user(tenant_id: UUID, body: UserCreate, session: DbSession) -> dict:
    """Creates a dashboard user. Without a password, a strong one is generated and returned once."""
    if await session.get(TenantModel, tenant_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found")
    password = body.password or secrets.token_urlsafe(12) + "7!"
    try:
        user = await create_user(
            session, tenant_id, body.email, password, body.full_name, body.role
        )
    except WeakPasswordError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except EmailTakenError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered") from exc
    await session.commit()
    return {
        "id": user.id,
        "email": user.email,
        "role": user.role,
        "password": None if body.password else password,
    }
