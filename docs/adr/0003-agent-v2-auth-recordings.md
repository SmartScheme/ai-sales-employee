# ADR 0003 — Agent v2, tools, dashboard auth, recordings

**Status:** accepted (2026-10-13)

1. **Two assistants per tenant** (inbound answers immediately; outbound waits for "Алло", has
   voicemail detection). Both are generated from the tenant row by
   `provision_vapi_assistant.py`, so an agency's script/knowledge lives in data, not code.
2. **STT = Soniox ru.** Deepgram nova-2 "ru" produced zero transcripts in live tests on this
   account while Soniox transcribed the same user correctly. Background denoising is off for
   the same reason. Revisit with A/B calls.
3. **Tools are answered synchronously by the webhook** but only record + enqueue; Telegram is
   sent by the outbox worker. Tool calls are idempotent per `toolCallId` (dedup key).
4. **Honesty constraint:** the agent sounds natural but must not deny being virtual when asked
   directly (consumer-protection / AI-disclosure rules, brand risk).
5. **Dashboard auth = users + server-side sessions** (scrypt, HttpOnly SameSite=Lax cookie,
   hashed session tokens, custom-header CSRF guard, login rate limit). API keys remain for
   machine clients. Limiter is per-process (move to Redis when scaling the API).
6. **Recordings stay in Vapi's private storage.** We fetch a 30-minute signed URL server-side
   per request; Telegram gets the audio file itself (no long-lived links).
7. **Dashboard CSP allows `unsafe-eval`/`blob:` scripts** because the Vapi/Daily WebRTC SDK
   requires them; mitigated by textContent-only rendering and no third-party content.
8. **CRM-lite in-product** (lead stage + note) so pilots work before any CRM integration; the
   CRM webhook stays the integration path.
9. **Daily digest scheduled by the dialer** (already the leader-elected singleton); outbox
   dedup key `daily:{tenant}:{local date}` makes it exactly-once per day.
10. **Erasure deletes outbox payloads too** — every PII-carrying event payload must include
    `call_session_id` (enforced by a regression test).
11. **CRM contract = signed, versioned webhooks + REST**, not per-CRM code in the core.
    `call.completed` for every finished call (incl. no-answer), `lead.updated` on stage change;
    HMAC-SHA256 over `timestamp.body` with a per-tenant secret, stable `event_id` for dedup.
    Native AmoCRM/Bitrix24 connectors can be added later as adapters consuming the same events.
