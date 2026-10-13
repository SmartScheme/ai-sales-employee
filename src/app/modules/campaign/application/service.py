from dataclasses import dataclass, field
from datetime import time
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.campaign.domain.entities import (
    InvalidPhoneNumberError,
    country_code_of,
    normalize_phone,
)
from app.modules.campaign.infrastructure.models import (
    CampaignContactModel,
    CampaignModel,
    ContactModel,
)
from app.modules.tenant.infrastructure.models import TenantModel

MAX_IMPORT_ROWS = 5000


class CampaignNotFoundError(Exception):
    pass


class InvalidCampaignError(ValueError):
    pass


@dataclass(frozen=True)
class ContactInput:
    phone_number: str
    first_name: str | None = None
    crm_external_id: str | None = None
    attributes: dict[str, str] | None = None


@dataclass
class ImportReport:
    upserted: int = 0
    enqueued: int = 0
    invalid: list[dict] = field(default_factory=list)


async def get_campaign(session: AsyncSession, tenant_id: UUID, campaign_id: UUID) -> CampaignModel:
    campaign = await session.scalar(
        select(CampaignModel).where(
            CampaignModel.id == campaign_id, CampaignModel.tenant_id == tenant_id
        )
    )
    if campaign is None:
        raise CampaignNotFoundError(str(campaign_id))
    return campaign


def validate_campaign_settings(
    timezone: str, start: time, end: time, max_attempts: int, retry_delay_minutes: int
) -> None:
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidCampaignError(f"Unknown timezone {timezone!r}") from exc
    if start == end:
        raise InvalidCampaignError("Calling window must not be empty")
    if not 1 <= max_attempts <= 5:
        raise InvalidCampaignError("max_attempts must be between 1 and 5")
    if retry_delay_minutes < 5:
        raise InvalidCampaignError("retry_delay_minutes must be at least 5")


def _clean_attributes(attrs: dict[str, str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in (attrs or {}).items():
        k, v = str(key).strip()[:60], str(value).strip()[:500]
        if k and v and len(out) < 30:
            out[k] = v
    return out


async def import_contacts(
    session: AsyncSession,
    tenant_id: UUID,
    rows: list[ContactInput],
    campaign_id: UUID | None = None,
) -> ImportReport:
    """Upsert contacts (dedup by phone per tenant) and optionally queue them in a campaign.
    Invalid rows are reported, not fatal. Commits once."""
    if len(rows) > MAX_IMPORT_ROWS:
        raise ValueError(f"At most {MAX_IMPORT_ROWS} rows per import")
    if campaign_id is not None:
        await get_campaign(session, tenant_id, campaign_id)

    report = ImportReport()
    cc = country_code_of(
        await session.scalar(select(TenantModel.settings).where(TenantModel.id == tenant_id))
    )
    valid: dict[str, ContactInput] = {}
    for index, row in enumerate(rows):
        try:
            phone = normalize_phone(row.phone_number, cc)
        except InvalidPhoneNumberError as exc:
            report.invalid.append(
                {"index": index, "phone_number": row.phone_number, "error": str(exc)}
            )
            continue
        valid[phone] = row  # last occurrence wins for duplicates inside the file

    contact_ids: list[UUID] = []
    if valid:
        stmt = insert(ContactModel).values(
            [
                {
                    "tenant_id": tenant_id,
                    "phone_number": phone,
                    "first_name": (r.first_name or None) and r.first_name[:100],
                    "crm_external_id": (r.crm_external_id or None) and r.crm_external_id[:100],
                    "attributes": _clean_attributes(r.attributes),
                }
                for phone, r in valid.items()
            ]
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_tenant_phone",
            set_={
                "first_name": func.coalesce(stmt.excluded.first_name, ContactModel.first_name),
                "crm_external_id": func.coalesce(
                    stmt.excluded.crm_external_id, ContactModel.crm_external_id
                ),
                # newer CRM export wins key-by-key, older keys are kept
                "attributes": ContactModel.attributes.op("||")(stmt.excluded.attributes),
            },
        ).returning(ContactModel.id)
        contact_ids = list((await session.scalars(stmt)).all())
        report.upserted = len(contact_ids)

    if campaign_id is not None and contact_ids:
        report.enqueued = await enqueue_contacts(session, tenant_id, campaign_id, contact_ids)
    await session.commit()
    return report


async def enqueue_contacts(
    session: AsyncSession, tenant_id: UUID, campaign_id: UUID, contact_ids: list[UUID]
) -> int:
    """Queue tenant-owned contacts into a campaign; already-queued contacts are ignored."""
    owned = (
        await session.scalars(
            select(ContactModel.id).where(
                ContactModel.tenant_id == tenant_id, ContactModel.id.in_(contact_ids)
            )
        )
    ).all()
    if not owned:
        return 0
    stmt = (
        insert(CampaignContactModel)
        .values(
            [{"tenant_id": tenant_id, "campaign_id": campaign_id, "contact_id": c} for c in owned]
        )
        .on_conflict_do_nothing(constraint="uq_campaign_contact")
        .returning(CampaignContactModel.id)
    )
    return len((await session.scalars(stmt)).all())


async def campaign_progress(session: AsyncSession, campaign_ids: list[UUID]) -> dict:
    rows = await session.execute(
        select(
            CampaignContactModel.campaign_id,
            CampaignContactModel.status,
            func.count(),
        )
        .where(CampaignContactModel.campaign_id.in_(campaign_ids))
        .group_by(CampaignContactModel.campaign_id, CampaignContactModel.status)
    )
    progress: dict[UUID, dict[str, int]] = {cid: {} for cid in campaign_ids}
    for cid, status, count in rows:
        progress[cid][status] = count
    return progress
