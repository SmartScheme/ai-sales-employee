"""Import a Zadarma (or generic BYO) SIP trunk and virtual number into Vapi.

Connects Vapi to a real telephone SIP trunk so the voice agent can place and receive
real phone calls outside of browser web-calls.

Usage:
  # With CLI arguments:
  uv run python scripts/import_sip_number.py \\
    --slug premium-estate \\
    --number +74951234567 \\
    --user 123456 \\
    --password secret_sip_pass \\
    --gateway pbx.zadarma.com

  # Or set in .env:
  #   ZADARMA_SIP_USER=123456
  #   ZADARMA_SIP_PASSWORD=secret_sip_pass
  #   ZADARMA_SIP_GATEWAY=pbx.zadarma.com
  #   ZADARMA_PHONE_NUMBER=+74951234567
  uv run python scripts/import_sip_number.py --slug premium-estate
"""

import argparse
import asyncio
import os
import re

import httpx
from sqlalchemy import select

import app.core.models  # noqa: F401
from app.core.config import get_settings
from app.core.database import SessionFactory, engine
from app.modules.tenant.infrastructure.models import TenantModel


def _clean_phone(raw: str) -> str:
    cleaned = re.sub(r"[^\d+]", "", raw.strip())
    if not cleaned.startswith("+") and cleaned:
        cleaned = "+" + cleaned
    return cleaned


async def run(
    slug: str,
    number: str | None = None,
    user: str | None = None,
    password: str | None = None,
    gateway: str | None = None,
) -> None:
    settings = get_settings()

    number = number or os.environ.get("ZADARMA_PHONE_NUMBER")
    user = user or settings.zadarma_sip_user or os.environ.get("ZADARMA_SIP_USER")
    pw = password or (
        settings.zadarma_sip_password.get_secret_value()
        if settings.zadarma_sip_password
        else os.environ.get("ZADARMA_SIP_PASSWORD")
    )
    gw = (
        gateway
        or settings.zadarma_sip_gateway
        or os.environ.get("ZADARMA_SIP_GATEWAY")
        or "pbx.zadarma.com"
    )

    if not number:
        raise SystemExit("Missing number: provide --number or set ZADARMA_PHONE_NUMBER in .env")
    if not user:
        raise SystemExit("Missing SIP user: provide --user or set ZADARMA_SIP_USER in .env")
    if not pw:
        raise SystemExit(
            "Missing SIP password: provide --password or set ZADARMA_SIP_PASSWORD in .env"
        )

    phone_normalized = _clean_phone(number)

    try:
        async with SessionFactory() as db:
            tenant = await db.scalar(select(TenantModel).where(TenantModel.slug == slug))
        if tenant is None:
            raise SystemExit(f"Tenant {slug!r} not found in database")

        headers = {
            "Authorization": f"Bearer {settings.vapi_api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }

        async with httpx.AsyncClient(
            base_url=settings.vapi_base_url, headers=headers, timeout=30
        ) as http:
            # 1. Create or verify BYO-SIP Credential on Vapi
            print(f"▶ Registering SIP trunk on Vapi ({gw}, user={user})...")
            cred_payload = {
                "provider": "byo-sip-trunk",
                "name": f"{tenant.name} SIP ({gw})",
                "gateways": [{"ip": gw, "inboundEnabled": True}],
                "outboundLeadingPlusEnabled": True,
                "outboundAuthenticationPlan": {
                    "authUsername": user,
                    "authPassword": pw,
                },
            }
            cred_resp = await http.post("/credential", json=cred_payload)
            if cred_resp.status_code >= 400:
                get_creds = await http.get("/credential")
                matching = (
                    [
                        c
                        for c in get_creds.json()
                        if isinstance(c, dict)
                        and c.get("provider") == "byo-sip-trunk"
                        and any(g.get("ip") == gw for g in c.get("gateways", []))
                    ]
                    if get_creds.status_code == 200
                    else []
                )
                if matching:
                    credential_id = matching[0]["id"]
                    print(f"  Reusing existing credential: {credential_id}")
                else:
                    raise SystemExit(
                        f"Vapi credential error {cred_resp.status_code}: {cred_resp.text}"
                    )
            else:
                credential_id = cred_resp.json()["id"]
                print(f"  Created SIP credential: {credential_id}")

            # 2. Register Phone Number in Vapi linked to Credential
            print(f"▶ Registering phone number {phone_normalized} on Vapi...")
            phone_payload = {
                "provider": "byo-phone-number",
                "name": f"{tenant.name} ({phone_normalized})",
                "number": phone_normalized,
                "credentialId": credential_id,
                "numberE164CheckEnabled": False,
            }
            if tenant.vapi_assistant_id:
                phone_payload["assistantId"] = tenant.vapi_assistant_id

            phone_resp = await http.post("/phone-number", json=phone_payload)
            if phone_resp.status_code >= 400:
                get_nums = await http.get("/phone-number")
                existing = (
                    [
                        n
                        for n in get_nums.json()
                        if isinstance(n, dict) and n.get("number") == phone_normalized
                    ]
                    if get_nums.status_code == 200
                    else []
                )
                if existing:
                    phone_id = existing[0]["id"]
                    print(f"  Reusing existing phone registration: {phone_id}")
                    if tenant.vapi_assistant_id:
                        await http.patch(
                            f"/phone-number/{phone_id}",
                            json={"assistantId": tenant.vapi_assistant_id},
                        )
                else:
                    raise SystemExit(
                        f"Vapi phone-number error {phone_resp.status_code}: {phone_resp.text}"
                    )
            else:
                phone_id = phone_resp.json()["id"]
                print(f"  Registered phone number: {phone_id}")

        # 3. Save phone_number_id to tenant in DB
        async with SessionFactory() as db, db.begin():
            row = await db.scalar(select(TenantModel).where(TenantModel.slug == slug))
            row.vapi_phone_number_id = phone_id

        print("\n✅ SIP trunk and phone number linked successfully!")
        print(f"   Tenant:               {slug} ({tenant.name})")
        print(f"   Phone Number:         {phone_normalized}")
        print(f"   Vapi Phone ID:        {phone_id}")
        print(f"   Vapi Credential ID:   {credential_id}")
        print("\nInbound routing tip for Zadarma dashboard:")
        print("   Set incoming call forwarding on your Zadarma number to the SIP extension.")
    finally:
        await engine.dispose()


def main() -> None:
    p = argparse.ArgumentParser(description="Import Zadarma/BYO SIP trunk into Vapi")
    p.add_argument("--slug", required=True, help="Tenant slug")
    p.add_argument("--number", help="Virtual phone number in E.164 (e.g. +74951234567)")
    p.add_argument("--user", help="Zadarma SIP login / extension")
    p.add_argument("--password", help="Zadarma SIP password")
    p.add_argument("--gateway", help="SIP gateway (default: pbx.zadarma.com)")
    args = p.parse_args()

    asyncio.run(
        run(
            slug=args.slug,
            number=args.number,
            user=args.user,
            password=args.password,
            gateway=args.gateway,
        )
    )


if __name__ == "__main__":
    from dotenv_loader import load_env  # noqa: F401

    main()
