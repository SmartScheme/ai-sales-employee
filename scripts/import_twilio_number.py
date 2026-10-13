"""Import a Twilio number into Vapi and make it the tenant's calling number.

Needed for outbound calls outside the US (Vapi's free numbers dial US only). In Twilio:
buy a number with Voice capability and enable Uzbekistan (+998) in
Voice -> Settings -> Geo permissions. Then put TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN in .env:

uv run python scripts/import_twilio_number.py --slug premium-estate --number +1XXXXXXXXXX
"""

import argparse
import asyncio
import os

import httpx
from sqlalchemy import select

import app.core.models  # noqa: F401
from app.core.config import get_settings
from app.core.database import SessionFactory, engine
from app.modules.campaign.domain.entities import normalize_phone
from app.modules.tenant.infrastructure.models import TenantModel


async def run(slug: str, number: str) -> None:
    sid, token = os.environ.get("TWILIO_ACCOUNT_SID"), os.environ.get("TWILIO_AUTH_TOKEN")
    if not (sid and token):
        raise SystemExit("Set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN in .env first")
    s = get_settings()
    try:
        async with SessionFactory() as db:
            tenant = await db.scalar(select(TenantModel).where(TenantModel.slug == slug))
        if tenant is None:
            raise SystemExit(f"Tenant {slug!r} not found")
        body = {
            "provider": "twilio",
            "number": normalize_phone(number),
            "twilioAccountSid": sid,
            "twilioAuthToken": token,
            "name": f"{tenant.name} (Twilio)"[:40],
        }
        if tenant.vapi_assistant_id:
            body["assistantId"] = tenant.vapi_assistant_id  # inbound calls to this number
        headers = {"Authorization": f"Bearer {s.vapi_api_key.get_secret_value()}"}
        async with httpx.AsyncClient(base_url=s.vapi_base_url, headers=headers, timeout=30) as http:
            resp = await http.post("/phone-number", json=body)
        if resp.status_code >= 400:
            raise SystemExit(f"Vapi error {resp.status_code}: {resp.text[:800]}")
        phone_id = resp.json()["id"]
        async with SessionFactory() as db, db.begin():
            row = await db.scalar(select(TenantModel).where(TenantModel.slug == slug))
            row.vapi_phone_number_id = phone_id
        print(f"vapi_phone_number_id={phone_id} -> tenant {slug}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    from dotenv_loader import load_env  # noqa: F401  (loads .env into os.environ)

    p = argparse.ArgumentParser()
    p.add_argument("--slug", required=True)
    p.add_argument("--number", required=True)
    a = p.parse_args()
    asyncio.run(run(a.slug, a.number))
