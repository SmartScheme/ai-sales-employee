import uuid

import httpx

import app.core.models  # noqa: F401
from app.core.database import SessionFactory
from app.core.security import generate_api_key, hash_api_key
from app.modules.tenant.infrastructure.models import TenantApiKeyModel, TenantModel
from app.modules.voice.infrastructure.vapi_client import VapiClient, VoiceProviderError

SECRET = {"X-Vapi-Secret": "test-webhook-secret"}
ADMIN = {"X-Admin-Key": "test-admin-key"}


class FakeVapi(VapiClient):
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail = False

    async def create_outbound_call(self, **kwargs) -> str:
        if self.fail:
            raise VoiceProviderError("boom")
        self.calls.append(kwargs)
        return f"vapi-{uuid.uuid4()}"

    async def recording_url(self, provider_call_id: str) -> str | None:
        return f"https://recordings.example/{provider_call_id}.wav?sig=1"


class FakeRecordings:
    def __init__(self, audio: bytes | None = b"RIFF-fake-wav") -> None:
        self.audio = audio

    async def fetch(self, provider_call_id: str) -> bytes | None:
        return self.audio


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.audio: list[tuple[str, bytes, str]] = []
        self.fail_times = 0

    async def send_audio(
        self,
        chat_id: str,
        audio: bytes,
        filename: str,
        caption: str,
        title: str | None = None,
        performer: str | None = None,
        duration: int | None = None,
    ) -> None:
        self.audio.append((chat_id, audio, filename))

    async def send_html(self, chat_id: str, html: str) -> None:
        if self.fail_times:
            self.fail_times -= 1
            raise httpx.ConnectError("down")
        self.sent.append((chat_id, html))


async def make_tenant(**overrides) -> tuple[uuid.UUID, str]:
    key = generate_api_key()
    async with SessionFactory() as s, s.begin():
        fields = {
            "name": "Demo Realty",
            "slug": f"t-{uuid.uuid4().hex[:8]}",
            "vapi_assistant_id": "asst",
            "vapi_phone_number_id": "pn",
            "telegram_chat_id": "-100123",
            **overrides,
        }
        t = TenantModel(**fields)
        s.add(t)
        await s.flush()
        s.add(TenantApiKeyModel(tenant_id=t.id, key_hash=hash_api_key(key)))
    return t.id, key


def end_of_call(vapi_id: str, structured: dict, reason="customer-ended-call") -> dict:
    return {
        "message": {
            "type": "end-of-call-report",
            "endedReason": reason,
            "call": {"id": vapi_id},
            "analysis": {"summary": "Клиент ищет квартиру", "structuredData": structured},
            "artifact": {
                "messages": [
                    {"role": "bot", "message": "Здравствуйте"},
                    {"role": "user", "message": "Да, актуально"},
                ],
                "recordingUrl": "https://storage.vapi.ai/rec.wav",
            },
            "durationSeconds": 74.2,
            "cost": 0.12,
        }
    }
