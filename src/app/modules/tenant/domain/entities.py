from dataclasses import dataclass, field
from typing import Any
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Tenant:
    """An agency using the platform. All per-agency behaviour comes from here, never from code."""

    id: UUID
    name: str
    slug: str
    is_active: bool
    vapi_assistant_id: str | None
    vapi_phone_number_id: str | None
    telegram_chat_id: str | None
    crm_webhook_url: str | None
    max_concurrent_calls: int = 2
    vapi_outbound_assistant_id: str | None = None
    settings: dict[str, Any] = field(default_factory=dict)

    @property
    def outbound_assistant_id(self) -> str | None:
        return self.vapi_outbound_assistant_id or self.vapi_assistant_id

    def can_place_calls(self) -> bool:
        return self.is_active and bool(self.outbound_assistant_id and self.vapi_phone_number_id)
