"""Run with: python -m app.presentation.workers.campaign_dialer

Only one instance dials at a time: a session-level Postgres advisory lock acts as leader
election, so extra replicas wait as hot standbys instead of double-dialing.
"""

import asyncio
import logging
import signal

import httpx
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import SessionFactory, engine
from app.core.logging import configure_logging
from app.modules.voice.application.dialer import CampaignDialer
from app.modules.voice.infrastructure.vapi_client import VapiClient

logger = logging.getLogger("campaign_dialer")
_LEADER_LOCK_ID = 7_340_001


async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except TimeoutError:
        pass


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    async with (
        httpx.AsyncClient(timeout=settings.http_timeout_seconds) as http,
        engine.connect() as lock_conn,
    ):
        while not stop.is_set():
            got = await lock_conn.scalar(text(f"SELECT pg_try_advisory_lock({_LEADER_LOCK_ID})"))
            await lock_conn.commit()
            if got:
                break
            logger.info("dialer standby: another instance holds the leader lock")
            await _sleep_or_stop(stop, 10)

        vapi = VapiClient(http, settings.vapi_api_key.get_secret_value(), settings.vapi_base_url)
        dialer = CampaignDialer(SessionFactory, vapi)
        logger.info("campaign dialer started (leader)")
        while not stop.is_set():
            try:
                placed = await dialer.tick()
                if placed:
                    logger.info("dialer_tick placed=%s", placed)
            except Exception:
                logger.exception("dialer_tick_error")
            await _sleep_or_stop(stop, settings.dialer_poll_interval_seconds)
    logger.info("campaign dialer stopped")


if __name__ == "__main__":
    asyncio.run(main())
