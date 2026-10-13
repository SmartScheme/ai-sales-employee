import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

import app.core.models  # noqa: F401  (register all mappers)
from app.core.config import get_settings
from app.core.database import SessionFactory, engine
from app.core.logging import configure_logging
from app.modules.voice.infrastructure.vapi_client import VapiClient
from app.presentation.api.v1 import (
    admin,
    auth,
    calls,
    campaigns,
    contacts,
    leads,
    me,
    stats,
    webhooks,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as http:
        app.state.http = http
        app.state.vapi = VapiClient(
            http, settings.vapi_api_key.get_secret_value(), settings.vapi_base_url
        )
        yield
    await engine.dispose()


app = FastAPI(title="AI Sales Employee", version="0.1.0", lifespan=lifespan)

api_v1 = APIRouter(prefix="/api/v1")
for module in (webhooks, auth, me, calls, leads, contacts, campaigns, stats, admin):
    api_v1.include_router(module.router)
app.include_router(api_v1)
app.include_router(webhooks.alias_router)


# Web calls load the pinned Vapi SDK from jsDelivr; Daily (Vapi's WebRTC layer) loads its
# call engine from c.daily.co (which requires eval) and talks to *.daily.co / Vapi.
# Daily's audio pipeline also loads AudioWorklets/workers from blob: URLs.
# Trade-off: 'unsafe-eval' is needed for the SDK; our own UI renders via textContent only.
_DASHBOARD_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-eval' 'wasm-unsafe-eval' blob: "
    "https://cdn.jsdelivr.net https://*.daily.co; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' https: blob:; "
    "connect-src 'self' https://api.vapi.ai wss://*.vapi.ai https://*.daily.co wss://*.daily.co "
    "https://cdn.jsdelivr.net https://*.vapi.ai; worker-src 'self' blob:; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'self'; report-uri /csp-report"
)


_access_log = logging.getLogger("access")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # Correlate one request across our logs; accept an upstream id if it looks sane.
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if 8 <= len(incoming) <= 64 and incoming.isalnum() else uuid4().hex
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    if not request.url.path.startswith(("/dashboard", "/health")):
        _access_log.info(
            "%s %s %s %.0fms rid=%s",
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - started) * 1000,
            request_id,
        )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.url.path.startswith("/dashboard"):
        response.headers["Content-Security-Policy"] = _DASHBOARD_CSP
        response.headers["Cache-Control"] = "no-cache"
    return response


app.mount(
    "/dashboard",
    StaticFiles(directory=Path(__file__).parent / "presentation" / "web", html=True),
    name="dashboard",
)


@app.post("/csp-report", include_in_schema=False, status_code=204)
async def csp_report(request: Request) -> None:
    """Browser CSP violation reports, logged so dashboard breakages are visible server-side."""
    body = (await request.body())[:2000]
    logging.getLogger("csp").warning("csp_violation %s", body.decode("utf-8", "replace"))


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse("/dashboard/")


@app.get("/health", tags=["ops"])
async def health() -> dict:
    """Liveness: the process is up."""
    return {"status": "ok"}


@app.get("/health/ready", tags=["ops"])
async def ready() -> dict:
    """Readiness: the database answers."""
    async with SessionFactory() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "ready"}
