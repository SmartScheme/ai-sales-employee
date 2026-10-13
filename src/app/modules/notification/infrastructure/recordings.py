import httpx

from app.modules.notification.domain.events import PermanentDeliveryError
from app.modules.voice.infrastructure.vapi_client import VapiClient

MAX_TELEGRAM_AUDIO_BYTES = 49 * 1024 * 1024


class RecordingFetcher:
    """Downloads a call recording via its short-lived signed URL."""

    def __init__(self, http: httpx.AsyncClient, vapi: VapiClient) -> None:
        self._http = http
        self._vapi = vapi

    async def fetch(self, provider_call_id: str) -> bytes | None:
        url = await self._vapi.recording_url(provider_call_id)
        if url is None:
            return None  # may not be uploaded yet -> caller decides
        resp = await self._http.get(url, timeout=60)
        resp.raise_for_status()
        if len(resp.content) > MAX_TELEGRAM_AUDIO_BYTES:
            raise PermanentDeliveryError("Recording exceeds Telegram's 50 MB limit")
        return resp.content
