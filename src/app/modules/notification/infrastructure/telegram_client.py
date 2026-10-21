import httpx

from app.modules.notification.domain.events import PermanentDeliveryError


class TelegramClient:
    def __init__(self, http: httpx.AsyncClient, bot_token: str | None) -> None:
        self._http = http
        self._token = bot_token

    async def send_html(self, chat_id: str, html: str) -> None:
        resp = await self._http.post(
            self._url("sendMessage"),
            json={
                "chat_id": chat_id,
                "text": html[:4096],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )
        self._check(resp)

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
        data: dict[str, str | int] = {
            "chat_id": chat_id,
            "caption": caption[:1024],
            "parse_mode": "HTML",
        }
        if title:
            data["title"] = title[:100]
        if performer:
            data["performer"] = performer[:100]
        if duration is not None:
            data["duration"] = int(duration)
        resp = await self._http.post(
            self._url("sendAudio"),
            data=data,
            files={"audio": (filename, audio, "audio/mpeg")},
            timeout=60,
        )
        self._check(resp)

    def _url(self, method: str) -> str:
        if not self._token:
            raise PermanentDeliveryError("TELEGRAM_BOT_TOKEN is not configured")
        return f"https://api.telegram.org/bot{self._token}/{method}"

    @staticmethod
    def _check(resp: httpx.Response) -> None:
        if resp.status_code == 429 or resp.status_code >= 500:
            resp.raise_for_status()  # transient → retried by the outbox
        if resp.status_code >= 400:
            # Description only; never echo the request URL (it contains the token).
            desc = resp.json().get("description", "") if resp.content else ""
            raise PermanentDeliveryError(f"Telegram {resp.status_code}: {desc}")
