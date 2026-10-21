"""AmoCRM integration tool:
1. Import 8,000+ contacts from AmoCRM CSV/XLSX export into a dialer campaign.
2. Push call outcomes (call.completed) back to AmoCRM leads/pipelines.
3. Test AmoCRM API connection and inspect pipeline stages.

Usage:
  # Inspect AmoCRM pipelines & status IDs:
  uv run python scripts/amocrm_integration.py inspect-pipelines \\
    --subdomain yourcompany \\
    --token your_long_lived_token

  # Import contacts from AmoCRM export into a campaign:
  uv run python scripts/amocrm_integration.py import-base \\
    --slug premium-estate \\
    --file amocrm_contacts.xlsx \\
    --campaign-title "AmoCRM Холодная база (8000)"
"""

import argparse
import asyncio
import csv
import io
import re
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

import app.core.models  # noqa: F401
from app.core.database import SessionFactory
from app.modules.campaign.application.service import enqueue_contacts
from app.modules.campaign.domain.entities import normalize_phone
from app.modules.campaign.infrastructure.models import CampaignModel, ContactModel
from app.modules.tenant.infrastructure.models import TenantModel


def _normalize_clean(phone: str) -> str | None:
    try:
        return normalize_phone(phone)
    except Exception:
        digits = re.sub(r"\D", "", phone)
        if len(digits) >= 9:
            return "+" + digits
        return None


class AmoCrmClient:
    def __init__(self, subdomain: str, token: str) -> None:
        self.subdomain = subdomain.replace(".amocrm.ru", "").strip()
        self.base_url = f"https://{self.subdomain}.amocrm.ru/api/v4"
        self.token = token.strip()
        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    async def get_pipelines(self) -> list[dict]:
        async with httpx.AsyncClient(headers=self.headers, timeout=20) as http:
            resp = await http.get(f"{self.base_url}/leads/pipelines")
            if resp.status_code >= 400:
                raise RuntimeError(f"AmoCRM API error {resp.status_code}: {resp.text}")
            data = resp.json()
            return data.get("_embedded", {}).get("pipelines", [])

    async def find_contact_by_phone(self, phone: str) -> dict | None:
        digits = re.sub(r"\D", "", phone)[-10:]
        async with httpx.AsyncClient(headers=self.headers, timeout=20) as http:
            resp = await http.get(f"{self.base_url}/contacts", params={"query": digits})
            if resp.status_code == 200:
                contacts = resp.json().get("_embedded", {}).get("contacts", [])
                if contacts:
                    return contacts[0]
            return None

    async def update_lead_status(
        self,
        lead_id: int,
        status_id: int,
        pipeline_id: int | None = None,
    ) -> None:
        payload: dict[str, Any] = {"id": lead_id, "status_id": status_id}
        if pipeline_id:
            payload["pipeline_id"] = pipeline_id
        async with httpx.AsyncClient(headers=self.headers, timeout=20) as http:
            resp = await http.patch(f"{self.base_url}/leads", json=[payload])
            if resp.status_code >= 400:
                raise RuntimeError(f"AmoCRM update lead error {resp.status_code}: {resp.text}")

    async def add_call_note(
        self,
        entity_type: str,  # "leads" or "contacts"
        entity_id: int,
        summary: str,
        duration_seconds: int,
        recording_url: str | None = None,
    ) -> None:
        text = (
            f"📞 AI Sales Employee — Результат звонка\n"
            f"Длительность: {duration_seconds} сек\n\n{summary}"
        )
        if recording_url:
            text += f"\n\n🎧 Запись разговора: {recording_url}"
        note_payload = [
            {
                "entity_id": entity_id,
                "note_type": "common",
                "params": {"text": text},
            }
        ]
        async with httpx.AsyncClient(headers=self.headers, timeout=20) as http:
            await http.post(
                f"{self.base_url}/{entity_type}/{entity_id}/notes",
                json=note_payload,
            )

    async def create_task(
        self,
        entity_id: int,
        text: str,
        responsible_user_id: int | None = None,
    ) -> None:
        task_payload: list[dict[str, Any]] = [
            {
                "text": text,
                "entity_id": entity_id,
                "entity_type": "leads",
                "task_type_id": 1,  # 1 = Call
            }
        ]
        if responsible_user_id:
            task_payload[0]["responsible_user_id"] = responsible_user_id
        async with httpx.AsyncClient(headers=self.headers, timeout=20) as http:
            await http.post(f"{self.base_url}/tasks", json=task_payload)


async def cmd_inspect_pipelines(subdomain: str, token: str) -> None:
    client = AmoCrmClient(subdomain, token)
    pipelines = await client.get_pipelines()
    print(f"\n📊 Pipelines for AmoCRM ({subdomain}):")
    for pipe in pipelines:
        print(f"\nВоронка: {pipe.get('name')} (ID: {pipe.get('id')})")
        statuses = pipe.get("_embedded", {}).get("statuses", [])
        for st in statuses:
            print(f"  └─ [{st.get('id')}] {st.get('name')}")


def _read_rows(file_path: Path) -> list[dict[str, str]]:
    suffix = file_path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        sheet = wb.active
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            return []
        headers = [str(cell or "").strip() for cell in rows[0]]
        items = []
        for row in rows[1:]:
            items.append(
                {headers[i]: str(row[i] or "").strip() for i in range(min(len(headers), len(row)))}
            )
        return items
    # CSV
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    return [dict(r) for r in reader]


def _sync_import_base(
    slug: str,
    file_path: Path,
    campaign_title: str | None = None,
) -> None:
    if not file_path.exists():
        raise SystemExit(f"File {file_path} not found")
    rows = _read_rows(file_path)
    print(f"Read {len(rows)} rows from {file_path.name}")
    asyncio.run(_async_import_base(slug, rows, campaign_title or f"AmoCRM База ({file_path.stem})"))


async def _async_import_base(
    slug: str,
    rows: list[dict[str, str]],
    campaign_title: str,
) -> None:
    async with SessionFactory() as db:
        tenant = await db.scalar(select(TenantModel).where(TenantModel.slug == slug))
    if tenant is None:
        raise SystemExit(f"Tenant {slug!r} not found")

    imported = 0
    skipped = 0
    contact_ids: list[Any] = []

    async with SessionFactory() as db, db.begin():
        for r in rows:
            phone_raw = ""
            for k in (
                "Телефон",
                "Телефоны",
                "Мобильный телефон",
                "Рабочий телефон",
                "Phone",
                "phone",
            ):
                if r.get(k):
                    phone_raw = r[k]
                    break
            if not phone_raw:
                for v in r.values():
                    if re.search(r"\d{7,}", v):
                        phone_raw = v
                        break

            phone = _normalize_clean(phone_raw)
            if not phone:
                skipped += 1
                continue

            name = ""
            for k in (
                "Имя",
                "Имя контакта",
                "Полное имя",
                "Название",
                "Контакт",
                "Name",
                "name",
            ):
                if r.get(k):
                    name = r[k]
                    break

            crm_id = r.get("ID") or r.get("ID контакта") or r.get("id")

            existing = await db.scalar(
                select(ContactModel).where(
                    ContactModel.tenant_id == tenant.id,
                    ContactModel.phone_number == phone,
                )
            )
            if existing:
                contact_ids.append(existing.id)
            else:
                contact = ContactModel(
                    tenant_id=tenant.id,
                    phone_number=phone,
                    first_name=name[:100] if name else None,
                    crm_external_id=str(crm_id)[:100] if crm_id else None,
                    attributes={k: v for k, v in r.items() if v},
                )
                db.add(contact)
                await db.flush()
                contact_ids.append(contact.id)
                imported += 1

    print(
        f"✅ Processed contacts: {imported} newly imported, "
        f"{len(contact_ids) - imported} existing, {skipped} skipped invalid."
    )

    async with SessionFactory() as db, db.begin():
        campaign = CampaignModel(tenant_id=tenant.id, title=campaign_title)
        db.add(campaign)
        await db.flush()
        enqueued = await enqueue_contacts(db, tenant.id, campaign.id, contact_ids)
        print(f"🚀 Campaign created: {campaign_title} (ID: {campaign.id})")
        print(f"   Contacts queued for dialing: {enqueued}")
        print("   Ready to start via Dashboard or: POST /api/v1/campaigns/{id}/start")


def main() -> None:
    p = argparse.ArgumentParser(description="AmoCRM integration assistant")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_inspect = sub.add_parser("inspect-pipelines", help="Inspect AmoCRM pipelines and status IDs")
    p_inspect.add_argument("--subdomain", required=True)
    p_inspect.add_argument("--token", required=True)

    p_import = sub.add_parser(
        "import-base", help="Import AmoCRM export file into contacts and campaign"
    )
    p_import.add_argument("--slug", required=True)
    p_import.add_argument("--file", required=True, type=Path)
    p_import.add_argument("--campaign-title")

    args = p.parse_args()

    if args.cmd == "inspect-pipelines":
        asyncio.run(cmd_inspect_pipelines(args.subdomain, args.token))
    elif args.cmd == "import-base":
        _sync_import_base(args.slug, args.file, args.campaign_title)


if __name__ == "__main__":
    from dotenv_loader import load_env  # noqa: F401

    main()
