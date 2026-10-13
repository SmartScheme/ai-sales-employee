"""Find the Telegram group the bot was added to and link it to a tenant.

1. Add the bot to the managers' group (and send any message there).
2. uv run python scripts/link_telegram_chat.py --slug <tenant-slug>

Waits up to --wait seconds, saves tenants.telegram_chat_id and sends a test message.
"""

import argparse
import asyncio
import time

import httpx
from sqlalchemy import update

import app.core.models  # noqa: F401
from app.core.config import get_settings
from app.core.database import SessionFactory, engine
from app.modules.tenant.infrastructure.models import TenantModel


def find_group_chats(http: httpx.Client, token: str) -> dict[int, str]:
    resp = http.get(f"https://api.telegram.org/bot{token}/getUpdates")
    resp.raise_for_status()
    chats: dict[int, str] = {}
    for upd in resp.json().get("result", []):
        for key in ("message", "my_chat_member", "channel_post"):
            chat = (upd.get(key) or {}).get("chat") or {}
            if chat.get("type") in ("group", "supergroup"):
                chats[chat["id"]] = chat.get("title", "")
    return chats


async def save(slug: str, chat_id: str) -> bool:
    async with SessionFactory() as s, s.begin():
        res = await s.execute(
            update(TenantModel).where(TenantModel.slug == slug).values(telegram_chat_id=chat_id)
        )
    await engine.dispose()
    return res.rowcount == 1


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--slug", required=True)
    p.add_argument("--wait", type=int, default=300)
    args = p.parse_args()
    token = get_settings().telegram_bot_token
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set")
    token = token.get_secret_value()

    deadline = time.monotonic() + args.wait
    with httpx.Client(timeout=15) as http:
        print("Waiting for the bot to be added to a group...")
        while True:
            chats = find_group_chats(http, token)
            if chats or time.monotonic() > deadline:
                break
            time.sleep(3)
        if not chats:
            raise SystemExit("No group found. Add the bot to the group and send a message.")
        if len(chats) > 1:
            listing = ", ".join(f"{cid} ({title})" for cid, title in chats.items())
            raise SystemExit(f"Several groups found: {listing}. Set telegram_chat_id manually.")
        [(chat_id, title)] = chats.items()
        if not asyncio.run(save(args.slug, str(chat_id))):
            raise SystemExit(f"Tenant {args.slug!r} not found")
        http.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": "✅ Бот подключён. Сюда будут приходить HOT-лиды."},
        ).raise_for_status()
        print(f"Linked tenant {args.slug} -> chat {chat_id} ({title})")


if __name__ == "__main__":
    main()
