"""Create a tenant and print its API key ONCE.

uv run python scripts/create_tenant.py --name "Demo Realty" --slug demo \
    --vapi-assistant-id ... --vapi-phone-number-id ... [--telegram-chat-id -100...]
"""

import argparse
import asyncio

import app.core.models  # noqa: F401
from app.core.database import SessionFactory, engine
from app.core.security import generate_api_key, hash_api_key
from app.modules.tenant.infrastructure.models import TenantApiKeyModel, TenantModel


async def main(args: argparse.Namespace) -> None:
    raw_key = generate_api_key()
    async with SessionFactory() as session, session.begin():
        tenant = TenantModel(
            name=args.name,
            slug=args.slug,
            vapi_assistant_id=args.vapi_assistant_id,
            vapi_phone_number_id=args.vapi_phone_number_id,
            telegram_chat_id=args.telegram_chat_id,
            crm_webhook_url=args.crm_webhook_url,
        )
        session.add(tenant)
        await session.flush()
        session.add(
            TenantApiKeyModel(tenant_id=tenant.id, key_hash=hash_api_key(raw_key), label="initial")
        )
    await engine.dispose()
    print(f"tenant_id={tenant.id}")
    print(f"api_key={raw_key}   <- store it now; only its hash is saved")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--slug", required=True)
    p.add_argument("--vapi-assistant-id")
    p.add_argument("--vapi-phone-number-id")
    p.add_argument("--telegram-chat-id")
    p.add_argument("--crm-webhook-url")
    asyncio.run(main(p.parse_args()))
