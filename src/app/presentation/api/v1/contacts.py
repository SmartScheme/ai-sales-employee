from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from app.modules.campaign.application.service import (
    CampaignNotFoundError,
    ContactInput,
    import_contacts,
)
from app.modules.campaign.domain.entities import (
    ANONYMOUS_CALLER,
    InvalidPhoneNumberError,
    country_code_of,
    normalize_phone,
)
from app.modules.campaign.infrastructure.contact_file import (
    MAX_BYTES,
    ROLES,
    ContactFileError,
    parse_contact_file,
)
from app.modules.campaign.infrastructure.models import ContactModel
from app.modules.notification.infrastructure.models import OutboxEventModel
from app.modules.tenant.domain.entities import Tenant
from app.modules.voice.infrastructure.models import CallSessionModel
from app.presentation.api.deps import CurrentTenant, DbSession, OwnerOnly

router = APIRouter(prefix="/contacts", tags=["contacts"])


class ContactIn(BaseModel):
    phone_number: str = Field(max_length=32)
    first_name: str | None = Field(default=None, max_length=100)
    crm_external_id: str | None = Field(default=None, max_length=100)
    attributes: dict[str, str] | None = Field(
        default=None, description="Extra CRM fields (≤30), shown to managers and the agent"
    )


class ImportRequest(BaseModel):
    contacts: list[ContactIn] = Field(min_length=1, max_length=5000)
    campaign_id: UUID | None = None


class ContactPatch(BaseModel):
    first_name: str | None = Field(default=None, max_length=100)
    do_not_call: bool | None = None


def _out(c: ContactModel) -> dict:
    return {
        "id": c.id,
        "phone_number": c.phone_number,
        "first_name": c.first_name,
        "crm_external_id": c.crm_external_id,
        "do_not_call": c.do_not_call,
        "attributes": c.attributes or {},
        "created_at": c.created_at,
    }


@router.post("/parse")
async def parse_file(tenant: CurrentTenant, file: Annotated[UploadFile, File()]) -> dict:
    """Reads an export from any CRM/Excel and suggests a column mapping. Nothing is saved."""
    content = await file.read(MAX_BYTES + 1)
    try:
        parsed = parse_contact_file(content, file.filename or "")
    except ContactFileError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    cc = country_code_of(tenant.settings)
    phone_col = parsed.mapping.index("phone") if "phone" in parsed.mapping else None
    valid = 0
    if phone_col is not None:
        for row in parsed.rows:
            try:
                normalize_phone(row[phone_col], cc)
                valid += 1
            except InvalidPhoneNumberError:
                pass
    return {
        "format": parsed.format,
        "encoding": parsed.encoding,
        "delimiter": parsed.delimiter,
        "columns": parsed.columns,
        "mapping": parsed.mapping,
        "roles": list(ROLES),
        "rows": parsed.rows,
        "total_rows": parsed.total_rows,
        "truncated": parsed.truncated,
        "valid_phones": valid,
        "default_country_code": cc,
    }


@router.post("/import")
async def import_(body: ImportRequest, tenant: CurrentTenant, session: DbSession) -> dict:
    try:
        report = await import_contacts(
            session,
            tenant.id,
            [
                ContactInput(c.phone_number, c.first_name, c.crm_external_id, c.attributes)
                for c in body.contacts
            ],
            body.campaign_id,
        )
    except CampaignNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Campaign not found") from exc
    return {"upserted": report.upserted, "enqueued": report.enqueued, "invalid": report.invalid}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create(body: ContactIn, tenant: CurrentTenant, session: DbSession) -> dict:
    report = await import_contacts(
        session,
        tenant.id,
        [ContactInput(body.phone_number, body.first_name, body.crm_external_id, body.attributes)],
    )
    if report.invalid:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, report.invalid[0]["error"])
    return await _by_phone(session, tenant, body.phone_number)


async def _by_phone(session, tenant: Tenant, raw_phone: str) -> dict:
    c = await session.scalar(
        select(ContactModel).where(
            ContactModel.tenant_id == tenant.id,
            ContactModel.phone_number
            == normalize_phone(raw_phone, country_code_of(tenant.settings)),
        )
    )
    return _out(c)


@router.get("")
async def list_(
    tenant: CurrentTenant,
    session: DbSession,
    search: Annotated[str | None, Query(max_length=50)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    # "anonymous" is a technical bucket for withheld-number / browser calls, not a client.
    stmt = select(ContactModel).where(
        ContactModel.tenant_id == tenant.id, ContactModel.phone_number != ANONYMOUS_CALLER
    )
    if search:
        like = f"%{search}%"
        stmt = stmt.where(
            ContactModel.phone_number.ilike(like) | ContactModel.first_name.ilike(like)
        )
    total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = await session.scalars(
        stmt.order_by(ContactModel.created_at.desc()).limit(limit).offset(offset)
    )
    return {"items": [_out(c) for c in rows], "total": total}


@router.patch("/{contact_id}")
async def patch(
    contact_id: UUID, body: ContactPatch, tenant: CurrentTenant, session: DbSession
) -> dict:
    c = await session.scalar(
        select(ContactModel).where(
            ContactModel.id == contact_id, ContactModel.tenant_id == tenant.id
        )
    )
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Contact not found")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(c, field, value)
    await session.commit()
    return _out(c)


@router.delete("/{contact_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[OwnerOnly])
async def erase(contact_id: UUID, tenant: CurrentTenant, session: DbSession) -> None:
    """Right-to-erasure: removes the contact, its calls, transcripts, qualifications, queue
    entries and any personal data still sitting in the notification outbox."""
    c = await session.scalar(
        select(ContactModel).where(
            ContactModel.id == contact_id, ContactModel.tenant_id == tenant.id
        )
    )
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Contact not found")
    if c.phone_number == ANONYMOUS_CALLER:
        # Would wipe every browser/withheld-number call of the agency in one click.
        raise HTTPException(status.HTTP_409_CONFLICT, "Service contact cannot be deleted")
    call_ids = [
        str(i)
        for i in await session.scalars(
            select(CallSessionModel.id).where(CallSessionModel.contact_id == c.id)
        )
    ]
    if call_ids:
        await session.execute(
            delete(OutboxEventModel).where(
                OutboxEventModel.tenant_id == tenant.id,
                OutboxEventModel.payload["call_session_id"].astext.in_(call_ids),
            )
        )
        # qualifications cascade from call_sessions
        await session.execute(delete(CallSessionModel).where(CallSessionModel.contact_id == c.id))
    await session.delete(c)  # campaign queue entries cascade
    await session.commit()
