"""Run with: python -m app.presentation.workers.outbox_consumer"""

import asyncio
import logging
import signal

import httpx

from app.core.config import get_settings
from app.core.database import SessionFactory
from app.core.logging import configure_logging
from app.modules.notification.application.dispatcher import OutboxDispatcher
from app.modules.notification.infrastructure.crm_webhook import CrmWebhookClient
from app.modules.notification.infrastructure.recordings import RecordingFetcher
from app.modules.notification.infrastructure.telegram_client import TelegramClient
from app.modules.voice.infrastructure.vapi_client import VapiClient

logger = logging.getLogger("outbox_worker")


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    token = settings.telegram_bot_token.get_secret_value() if settings.telegram_bot_token else None
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as http:
        vapi = VapiClient(http, settings.vapi_api_key.get_secret_value(), settings.vapi_base_url)
        dispatcher = OutboxDispatcher(
            SessionFactory,
            TelegramClient(http, token),
            CrmWebhookClient(http),
            settings.outbox_max_attempts,
            recordings=RecordingFetcher(http, vapi),
        )
        logger.info("outbox worker started")
        while not stop.is_set():
            try:
                handled = await dispatcher.process_batch(settings.outbox_batch_size)
            except Exception:
                logger.exception("outbox_batch_error")  # e.g. DB down; keep the worker alive
                handled = 0
            if handled == 0:
                try:
                    await asyncio.wait_for(stop.wait(), settings.outbox_poll_interval_seconds)
                except TimeoutError:
                    pass
    logger.info("outbox worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
