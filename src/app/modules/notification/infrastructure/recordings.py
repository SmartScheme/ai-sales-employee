import asyncio
import logging

import httpx

from app.modules.notification.domain.events import PermanentDeliveryError
from app.modules.voice.infrastructure.vapi_client import VapiClient

logger = logging.getLogger(__name__)

MAX_TELEGRAM_AUDIO_BYTES = 49 * 1024 * 1024


async def convert_wav_to_mp3(wav_bytes: bytes) -> bytes:
    """Converts WAV bytes to MP3 using ffmpeg (mono, 64kbps); falls back to raw bytes."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-i",
            "pipe:0",
            "-f",
            "mp3",
            "-b:a",
            "64k",
            "-ac",
            "1",
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(input=wav_bytes), timeout=30)
        if proc.returncode == 0 and stdout:
            logger.info("converted_wav_to_mp3 orig=%d mp3=%d", len(wav_bytes), len(stdout))
            return stdout
        logger.warning(
            "ffmpeg_conversion_failed rc=%s stderr=%s",
            proc.returncode,
            stderr[:200] if stderr else "",
        )
    except Exception as exc:
        logger.warning("ffmpeg_conversion_error: %s", exc)
    return wav_bytes


class RecordingFetcher:
    """Downloads a call recording via its short-lived signed URL and returns MP3 bytes."""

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
        return await convert_wav_to_mp3(resp.content)
