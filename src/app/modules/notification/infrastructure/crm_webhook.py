import hashlib
import hmac
import json
import time

import httpx

from app.modules.notification.domain.events import PermanentDeliveryError

USER_AGENT = "AI-Sales-Employee-Webhooks/1"


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """`sha256=` HMAC over "<timestamp>.<raw body>" (Stripe-style; see docs/CRM_INTEGRATION.md)."""
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


class CrmWebhookClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def post(
        self, url: str, payload: dict, idempotency_key: str, secret: str | None = None
    ) -> int:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
            "Idempotency-Key": idempotency_key,
            "X-ASE-Event": str(payload.get("event", "")),
            "X-ASE-Timestamp": timestamp,
        }
        if secret:
            headers["X-ASE-Signature"] = sign(secret, timestamp, body)
        resp = await self._http.post(url, content=body, headers=headers, follow_redirects=False)
        if resp.status_code == 429 or resp.status_code >= 500:
            resp.raise_for_status()  # transient -> outbox retries with backoff
        if resp.status_code >= 400:
            raise PermanentDeliveryError(f"CRM webhook returned {resp.status_code}")
        return resp.status_code
