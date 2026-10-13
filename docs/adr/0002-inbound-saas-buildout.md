# ADR 0002 — Inbound routing, reporting, dialer, dashboard

**Status:** accepted (2026-10-13)

1. **Inbound calls are first-class.** A webhook for an unknown call is routed to a tenant by Vapi
   phone-number id, then assistant id (must match exactly one active tenant); contact and
   session are created on the fly. Calls that match no tenant are logged and ignored.
2. **One assistant per tenant.** Inbound calls carry no per-call variables, so the agency name is
   baked into the tenant's assistant (`provision_vapi_assistant.py`).
3. **Extractor-agnostic structured data.** `vapi_payload.canonical_structured_data` maps
   dashboard field names (`region`, `budget`, `investment_intent`, …) and both Vapi formats
   (`analysis.structuredData`, `artifact.structuredOutputs`) to canonical keys; raw data is kept.
4. **HOT does not require explicit broker consent by default** (inbound callers asked for
   contact); enable per tenant for outbound reactivation. A stated region/budget implies relevance.
5. **Reporting is a separate read-side module** (`modules/reporting`) with SQL aggregates for
   pilot KPIs; no denormalised counters yet.
6. **Dialer = single leader** via Postgres advisory lock; standby replicas wait. Per-tenant
   concurrency, local-time calling window, retry policy, DNC, stale-call reaper (late reports
   still processed). Risk: if the leader's lock connection drops, a standby can take over while
   the old leader finishes its tick — bounded by the per-contact advisory lock in TriggerCall.
7. **Dashboard is static HTML/JS served by FastAPI** (no build, strict CSP, textContent-only
   rendering). API key lives in sessionStorage.

## Still deferred
Postgres RLS, partitioning, CRM pull integrations, recording copy to own storage (Vapi URLs can
expire), per-user dashboard accounts/roles, billing.
