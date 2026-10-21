from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process-wide settings. Tenant-specific config lives in the database, never here."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://app:app@localhost:5433/sales_ai"

    vapi_api_key: SecretStr
    vapi_base_url: str = "https://api.vapi.ai"
    # Shared secret Vapi sends back in the X-Vapi-Secret header on every webhook.
    vapi_webhook_secret: SecretStr
    # Browser-safe key used by the dashboard's "talk to AI" web call (Vapi Web SDK).
    vapi_public_key: str | None = None
    # Public URL of this backend (e.g. ngrok) — used when provisioning assistants.
    public_base_url: str = "http://localhost:8000"

    telegram_bot_token: SecretStr | None = None
    admin_telegram_chat_id: str | None = None
    elevenlabs_api_key: SecretStr | None = None
    zadarma_sip_user: str | None = None
    zadarma_sip_password: SecretStr | None = None
    zadarma_sip_gateway: str = "pbx.zadarma.com"

    http_timeout_seconds: float = 10.0
    outbox_poll_interval_seconds: float = 2.0
    outbox_batch_size: int = 20
    outbox_max_attempts: int = 8

    dialer_poll_interval_seconds: float = 5.0

    # Platform-operator key for /api/v1/admin. Admin API is disabled when unset.
    admin_api_key: SecretStr | None = None

    log_level: str = "INFO"
    log_json: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
