import logging
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.core.config import get_settings
from app.core.security import constant_time_equals
from app.modules.voice.application.process_webhook import ProcessVapiWebhookUseCase
from app.presentation.api.deps import DbSession

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
logger = logging.getLogger(__name__)


def _verify(x_vapi_secret: str | None, authorization: str | None) -> None:
    expected = get_settings().vapi_webhook_secret.get_secret_value()
    provided = x_vapi_secret or (authorization or "").removeprefix("Bearer ").strip()
    if not provided or not constant_time_equals(provided, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid webhook secret")


# Mounted twice: /api/v1/webhooks/vapi and the short /vapi/webhook used in the Vapi dashboard.
alias_router = APIRouter(tags=["webhooks"])


@router.post("/vapi", status_code=status.HTTP_200_OK)
@alias_router.post("/vapi/webhook", status_code=status.HTTP_200_OK)
async def vapi_webhook(
    request: Request,
    session: DbSession,
    x_vapi_secret: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> dict:
    _verify(x_vapi_secret, authorization)
    body = await request.json()
    message = body.get("message") if isinstance(body, dict) else None
    if not isinstance(message, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Missing message object")
    # Errors propagate as 500 so Vapi retries; processing is idempotent.
    response = await ProcessVapiWebhookUseCase(session).execute(message)
    # Tool-call answers must come back in this response (Vapi ignores non-200 bodies).
    return response or {"ok": True}
