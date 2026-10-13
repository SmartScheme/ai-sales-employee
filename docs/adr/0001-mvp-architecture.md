# ADR 0001 — MVP architecture

**Status:** accepted (2026-10-13)

## Decisions
1. **Modular monolith, not microservices.** Bounded contexts are packages with
   domain/application/infrastructure layers. One deployable + one worker process. Split only when
   scaling or ownership requires it.
2. **LLM extracts, rules decide.** Vapi `analysisPlan.structuredDataSchema` extracts facts; the
   deterministic `qualification.domain.rules.qualify` assigns the category using a per-tenant
   `QualificationPolicy` (`tenants.settings.qualification`). Scoring is testable and explainable;
   no extra OpenAI key/latency in our backend.
3. **Transactional outbox on Postgres, no Redis/Celery yet.** Webhook writes session, qualification
   and outbox rows in one transaction. Worker claims events with `FOR UPDATE SKIP LOCKED`,
   exponential backoff, `FAILED` after N attempts (dead letter). Delivery is at-least-once;
   `dedup_key` stops producer duplicates, CRM gets an `Idempotency-Key`.
4. **Webhook idempotency** via row lock on the call session + `ended_at` check; unique
   `qualifications.call_session_id` as a backstop.
5. **Tenant isolation at the application layer** (every query filters by `tenant_id`, API key →
   tenant). Postgres RLS deferred: it needs a per-request `SET LOCAL app.tenant_id` and a separate
   role for the cross-tenant worker/webhook paths.
6. **One shared assistant**, agency name injected per call via `variableValues`; a tenant can get
   its own `vapi_assistant_id` for a custom script or voice.

## Deferred
RLS, call-log partitioning, campaign batch dispatcher with CPS limits, admin API for tenants,
SSRF allow-listing for tenant CRM URLs, recording download to our own storage (Vapi URLs expire).
