import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.campaign.domain.entities import country_code_of, normalize_phone
from app.modules.campaign.infrastructure.models import CampaignModel, ContactModel
from app.modules.tenant.domain.entities import Tenant
from app.modules.tenant.domain.errors import TenantNotConfiguredError
from app.modules.voice.application.queries import ACTIVE_STATUSES, STALE_AFTER
from app.modules.voice.domain.entities import CallStatus
from app.modules.voice.infrastructure.models import CallSessionModel
from app.modules.voice.infrastructure.vapi_client import VapiClient, VoiceProviderError

logger = logging.getLogger(__name__)


class CallAlreadyInProgressError(Exception):
    pass


class CampaignNotFoundError(Exception):
    pass


class CallPlacementError(Exception):
    """The provider refused/failed the call; a FAILED call session was recorded."""

    def __init__(self, call_session_id: UUID, reason: str) -> None:
        super().__init__(reason)
        self.call_session_id = call_session_id


@dataclass(frozen=True)
class TriggerCallCommand:
    phone_number: str
    first_name: str | None = None
    campaign_id: UUID | None = None


@dataclass(frozen=True)
class TriggerCallResult:
    call_session_id: UUID
    contact_id: UUID
    provider_call_id: str
    status: CallStatus


class TriggerCallUseCase:
    def __init__(self, session: AsyncSession, vapi: VapiClient) -> None:
        self._session = session
        self._vapi = vapi

    async def execute(self, tenant: Tenant, cmd: TriggerCallCommand) -> TriggerCallResult:
        if not tenant.can_place_calls():
            raise TenantNotConfiguredError("Tenant has no active Vapi assistant/phone number")
        phone = normalize_phone(cmd.phone_number, country_code_of(tenant.settings))

        if cmd.campaign_id is not None:
            owned = await self._session.scalar(
                select(CampaignModel.id).where(
                    CampaignModel.id == cmd.campaign_id, CampaignModel.tenant_id == tenant.id
                )
            )
            if owned is None:
                raise CampaignNotFoundError(str(cmd.campaign_id))

        contact_id = await self._upsert_contact(tenant.id, phone, cmd.first_name)
        await self._ensure_no_active_call(tenant.id, contact_id)

        call = CallSessionModel(
            tenant_id=tenant.id,
            campaign_id=cmd.campaign_id,
            contact_id=contact_id,
            phone_number=phone,
            call_status=CallStatus.INITIATED,
        )
        self._session.add(call)
        # Commit before dialing so a fast webhook can always find the session.
        await self._session.commit()

        try:
            provider_call_id = await self._vapi.create_outbound_call(
                assistant_id=tenant.outbound_assistant_id or "",
                phone_number_id=tenant.vapi_phone_number_id or "",
                customer_number=phone,
                customer_name=cmd.first_name,
                metadata={"tenant_id": str(tenant.id), "call_session_id": str(call.id)},
                variable_values={
                    "agency_name": tenant.name,
                    "customer_name": cmd.first_name or "",
                    "customer_notes": await self._crm_notes(contact_id),
                },
            )
        except VoiceProviderError as exc:
            call.call_status = CallStatus.FAILED
            call.error_message = str(exc)
            call.ended_at = datetime.now(UTC)
            await self._session.commit()
            logger.warning("call_trigger_failed tenant=%s call=%s", tenant.id, call.id)
            raise CallPlacementError(call.id, str(exc)) from exc

        # The webhook may already have linked the id via metadata; don't clobber its status.
        await self._session.refresh(call)
        call.vapi_call_id = provider_call_id
        await self._session.commit()
        logger.info(
            "call_triggered tenant=%s call=%s vapi=%s", tenant.id, call.id, provider_call_id
        )
        return TriggerCallResult(
            call.id, contact_id, provider_call_id, CallStatus(call.call_status)
        )

    async def _crm_notes(self, contact_id: UUID) -> str:
        """Extra CRM fields as one line for the agent ("Интересовался: 2-комн; Район: Чиланзар")."""
        attrs = await self._session.scalar(
            select(ContactModel.attributes).where(ContactModel.id == contact_id)
        )
        return "; ".join(f"{k}: {v}" for k, v in (attrs or {}).items())[:800]

    async def _upsert_contact(self, tenant_id: UUID, phone: str, first_name: str | None) -> UUID:
        stmt = insert(ContactModel).values(
            tenant_id=tenant_id, phone_number=phone, first_name=first_name
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_tenant_phone",
            set_={"first_name": func.coalesce(stmt.excluded.first_name, ContactModel.first_name)},
        ).returning(ContactModel.id)
        return (await self._session.execute(stmt)).scalar_one()

    async def _ensure_no_active_call(self, tenant_id: UUID, contact_id: UUID) -> None:
        # Serialise concurrent triggers for the same contact until our insert commits.
        await self._session.execute(
            select(func.pg_advisory_xact_lock(func.hashtext(str(contact_id))))
        )
        active = await self._session.scalar(
            select(CallSessionModel.id).where(
                CallSessionModel.tenant_id == tenant_id,
                CallSessionModel.contact_id == contact_id,
                CallSessionModel.call_status.in_(ACTIVE_STATUSES),
                CallSessionModel.created_at > datetime.now(UTC) - STALE_AFTER,
            )
        )
        if active is not None:
            raise CallAlreadyInProgressError(str(active))
