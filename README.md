<div align="center">

# AI Sales Employee

**A 24/7 AI sales manager for real-estate agencies — multi-tenant voice SaaS.**

Calls leads and answers inbound calls in natural Russian, qualifies every conversation
(HOT / WARM / COLD / NOT_INTERESTED), alerts managers in Telegram *while the call is still
live*, calls clients back at the time they asked, and reports cost per lead.

Built by **SHIROKOV DEUS TECHNOLOGIES**

[![CI](https://github.com/miraziz-Developer/ai-sales-employee/actions/workflows/ci.yml/badge.svg)](https://github.com/miraziz-Developer/ai-sales-employee/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-3776AB)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1)

</div>

---

## What it does

| | |
|---|---|
| 📞 **Talks like a person** | Russian voice agent: short natural replies, handles interruptions, objections and misheard words, never invents prices |
| 🎯 **Qualifies every call** | Region, budget, purpose, timeline, property type → deterministic HOT/WARM/COLD rules per agency |
| ⚡ **Real-time handoff** | Hot client on the line → Telegram alert to managers mid-call; after the call: card + audio recording |
| 🔁 **Follow-ups on its own** | "Call me tomorrow at six" → the dialer calls back at that exact time |
| 🧠 **Conversation intelligence** | AI summary, transcript, mood, objections, next step and a 1–10 quality score for every call |
| 📊 **Pilot economics** | Contact rate, qualification rate, hot ratio, cost per call / qualified lead / hot lead, daily Telegram digest |
| 🏢 **Multi-tenant SaaS** | Each agency: own number, assistants, script & knowledge base, rules, users, Telegram group, CRM |
| 🔌 **Any CRM** | REST API in, HMAC-signed versioned webhooks out (`call.completed`, `lead.updated`) |

## Architecture

```mermaid
flowchart LR
    phone((Client)) <-->|voice| vapi[Vapi<br/>Deepgram STT · gpt-4.1-mini · Azure TTS]
    vapi -->|status · tool-calls · end-of-call<br/>X-Vapi-Secret| api[FastAPI<br/>webhook + REST + dashboard]
    api --> db[(PostgreSQL)]
    api -->|one transaction| outbox[(Outbox)]
    outbox --> worker[Outbox worker<br/>retries · dead-letter]
    worker --> tg[Telegram]
    worker --> crm[CRM webhook<br/>HMAC-signed]
    dialer[Campaign dialer<br/>leader-elected] -->|outbound calls| vapi
    dialer --> db
    web[Dashboard] --> api
```

* **Modular monolith** with DDD bounded contexts — `tenant`, `campaign`, `voice`, `qualification`,
  `notification`, `identity`, `reporting` — each split into `domain / application / infrastructure`.
* **The LLM extracts facts, rules decide.** Lead category comes from per-tenant deterministic
  rules, so results are explainable and testable.
* **Nothing is lost:** call update, qualification, queue progress and outbound notifications are
  committed atomically (transactional outbox, at-least-once delivery, idempotent receivers).

Decisions and trade-offs: [`docs/adr/`](docs/adr).

## Quick start (local)

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), Docker, [ngrok](https://ngrok.com/) (for Vapi webhooks).

```bash
cp .env.example .env            # fill in Vapi / Telegram keys, generate secrets
uv sync
./scripts/dev_up.sh             # Postgres → migrations → API → worker → dialer → ngrok → Vapi webhook sync
open http://localhost:8000/dashboard/
./scripts/dev_down.sh
```

## Onboard an agency

```bash
# 1. tenant + API key (or POST /api/v1/admin/tenants with X-Admin-Key)
uv run python scripts/create_tenant.py --name "Agency" --slug agency --vapi-phone-number-id <id>
# 2. inbound + outbound assistants from the tenant's settings (script, knowledge, voice, tools)
uv run python scripts/provision_vapi_assistant.py --slug agency --apply
# 3. dashboard login
uv run python scripts/create_user.py --slug agency --email owner@agency.uz --role owner
# 4. Telegram: add the bot to the managers' group, then
uv run python scripts/link_telegram_chat.py --slug agency
```

Per-agency settings (`tenants.settings`): `knowledge`, `agent_name`, `agency_name_spoken`,
`broker_callback`, `timezone`, `default_country_code`, `daily_report_hour`,
`qualification.hot_required_fields`, `qualification.hot_requires_broker_consent`.

## API

Interactive docs at `/docs`. Tenant endpoints accept `X-API-Key` (integrations) or the dashboard
session cookie (writes require `X-Requested-With`).

| Area | Endpoints |
|---|---|
| Calls | `GET /api/v1/calls` · `GET /calls/{id}` · `GET /calls/{id}/recording` · `PATCH /calls/{id}/lead` · `GET /calls/export.csv` · `POST /calls/trigger` |
| Contacts | `POST /api/v1/contacts/import` · `POST /contacts` · `GET /contacts` · `PATCH/DELETE /contacts/{id}` |
| Campaigns | `POST /api/v1/campaigns` · `POST /campaigns/{id}/contacts` · `POST /campaigns/{id}/start\|pause` |
| Reporting | `GET /api/v1/stats` |
| Auth | `POST /api/v1/auth/login` · `/logout` · `/change-password` |
| Admin | `/api/v1/admin/tenants…` (users, API keys, CRM webhook secret & test) |
| Vapi | `POST /vapi/webhook` |

CRM integration guide (RU): [`docs/CRM_INTEGRATION.md`](docs/CRM_INTEGRATION.md).

## Project layout

```
src/app/
  core/                 config, database, security, logging
  modules/<context>/    domain · application · infrastructure
  presentation/
    api/v1/             REST routers
    workers/            outbox_consumer, campaign_dialer
    web/                dashboard (static, CSP-locked)
migrations/             Alembic
scripts/                dev_up/down, provisioning, onboarding, webhook sync
deploy/                 Caddyfile, backup script
docs/                   ADRs, CRM integration
tests/                  unit + integration (real Postgres)
```

## Quality

```bash
docker compose up -d --wait     # tests use the sales_ai_test database
uv run pytest                   # unit + integration tests
uv run ruff check src tests scripts && uv run ruff format --check src tests scripts
uv run alembic check            # models and migrations in sync
```

CI runs all of the above on every push and pull request.

## Deploy

`docker compose --profile app up -d --build --wait` → Postgres, migrations, API, worker, dialer,
nightly backups (14-day retention) and Caddy with automatic HTTPS for `DOMAIN`.
Step-by-step server guide (UZ): [`DEPLOY.md`](DEPLOY.md).

## Security

* Secrets only in `.env` (never committed). Webhooks authenticated with a shared secret;
  outgoing CRM webhooks HMAC-signed with per-tenant keys and timestamps.
* Tenant isolation on every query; owner/manager roles; scrypt passwords; HttpOnly session
  cookies with CSRF guard and login rate limiting; SSRF-safe tenant URLs.
* Strict CSP on the dashboard; recordings served via short-lived signed URLs only.
* Right to erasure per contact (calls, transcripts, queued notifications).

## Documentation

| Document | Language |
|---|---|
| [DEMO.md](DEMO.md) — demo run-of-show | Uzbek |
| [DEPLOY.md](DEPLOY.md) — production server guide | Uzbek |
| [docs/CRM_INTEGRATION.md](docs/CRM_INTEGRATION.md) — webhook & API contract | Russian |
| [docs/adr/](docs/adr) — architecture decisions | English |

---

<sub>© SHIROKOV DEUS TECHNOLOGIES. Proprietary — all rights reserved.</sub>
