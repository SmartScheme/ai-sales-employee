"""Point every tenant's Vapi assistant at the current public URL of this backend.

Uses the running ngrok agent's URL when available (falls back to PUBLIC_BASE_URL), writes it
to .env, and PATCHes only `server` (url + secret header) on each tenant assistant.

uv run python scripts/sync_vapi_webhook.py [--dry-run]
"""

import argparse
import asyncio
import re
from pathlib import Path

import httpx
from sqlalchemy import select

import app.core.models  # noqa: F401
from app.core.config import get_settings
from app.core.database import SessionFactory, engine
from app.modules.tenant.infrastructure.models import TenantModel

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def ngrok_url() -> str | None:
    try:
        tunnels = httpx.get("http://127.0.0.1:4040/api/tunnels", timeout=2).json()["tunnels"]
    except (httpx.HTTPError, KeyError, ValueError):
        return None
    return next((t["public_url"] for t in tunnels if t["public_url"].startswith("https")), None)


def write_env(url: str) -> None:
    if not ENV_FILE.exists():  # inside containers config comes from the environment
        return
    text = ENV_FILE.read_text()
    line = f"PUBLIC_BASE_URL={url}"
    text = (
        re.sub(r"^PUBLIC_BASE_URL=.*$", line, text, flags=re.M)
        if re.search(r"^PUBLIC_BASE_URL=", text, flags=re.M)
        else text.rstrip("\n") + f"\n{line}\n"
    )
    ENV_FILE.write_text(text)


async def assistant_ids() -> list[str]:
    async with SessionFactory() as s:
        rows = (
            await s.execute(
                select(TenantModel.vapi_assistant_id, TenantModel.vapi_outbound_assistant_id).where(
                    TenantModel.is_active.is_(True)
                )
            )
        ).all()
    await engine.dispose()
    return sorted({aid for row in rows for aid in row if aid})


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    s = get_settings()
    base = (ngrok_url() or s.public_base_url).rstrip("/")
    if not base.startswith("https://"):
        raise SystemExit(f"Public URL must be https, got {base!r}. Is ngrok running?")
    webhook = f"{base}/vapi/webhook"
    server = {
        "url": webhook,
        "headers": {"X-Vapi-Secret": s.vapi_webhook_secret.get_secret_value()},
    }
    ids = asyncio.run(assistant_ids())
    print(f"webhook: {webhook}\nassistants: {len(ids)}")
    if args.dry_run:
        return
    write_env(base)
    headers = {"Authorization": f"Bearer {s.vapi_api_key.get_secret_value()}"}
    with httpx.Client(base_url=s.vapi_base_url, headers=headers, timeout=20) as http:
        for aid in ids:
            r = http.patch(f"/assistant/{aid}", json={"server": server})
            status = "ok" if r.status_code < 400 else f"ERROR {r.status_code} {r.text[:200]}"
            print(f"  {aid}: {status}")


if __name__ == "__main__":
    main()
