import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class VoiceProviderError(Exception):
    pass


class VapiClient:
    """Thin adapter over the Vapi REST API. Holds no tenant state."""

    def __init__(self, http: httpx.AsyncClient, api_key: str, base_url: str) -> None:
        self._http = http
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._base_url = base_url.rstrip("/")

    async def create_outbound_call(
        self,
        *,
        assistant_id: str,
        phone_number_id: str,
        customer_number: str,
        customer_name: str | None,
        metadata: dict[str, str],
        variable_values: dict[str, Any],
    ) -> str:
        body: dict[str, Any] = {
            "assistantId": assistant_id,
            "phoneNumberId": phone_number_id,
            "customer": {"number": customer_number},
            "metadata": metadata,
            "assistantOverrides": {"variableValues": variable_values},
        }
        if customer_name:
            body["customer"]["name"] = customer_name[:40]
        try:
            resp = await self._http.post(f"{self._base_url}/call", json=body, headers=self._headers)
        except httpx.HTTPError as exc:
            raise VoiceProviderError(f"Vapi unreachable: {exc.__class__.__name__}") from exc
        if resp.status_code >= 400:
            # Vapi error bodies contain validation messages, not secrets.
            raise VoiceProviderError(f"Vapi rejected call ({resp.status_code}): {resp.text[:500]}")
        call_id = resp.json().get("id")
        if not call_id:
            raise VoiceProviderError("Vapi response missing call id")
        return call_id

    async def recording_url(self, provider_call_id: str) -> str | None:
        """Short-lived signed URL of the call's mono recording (Vapi answers with a 302)."""
        try:
            resp = await self._http.get(
                f"{self._base_url}/call/{provider_call_id}/mono-recording",
                headers=self._headers,
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise VoiceProviderError(f"Vapi unreachable: {exc.__class__.__name__}") from exc
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location", "")
            return location if location.startswith("https://") else None
        if resp.status_code == 404:
            return None
        raise VoiceProviderError(f"Vapi recording lookup failed ({resp.status_code})")
