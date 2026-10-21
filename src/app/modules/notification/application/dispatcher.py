import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.notification.application.formatting import (
    callback_card,
    daily_report_card,
    hot_lead_card,
    live_handoff_card,
)
from app.modules.notification.domain.events import (
    OutboxEventType,
    OutboxStatus,
    PermanentDeliveryError,
)
from app.modules.notification.infrastructure.crm_webhook import CrmWebhookClient
from app.modules.notification.infrastructure.models import OutboxEventModel
from app.modules.tenant.infrastructure.models import TenantModel

logger = logging.getLogger(__name__)


def backoff(attempt: int) -> timedelta:
    """5s, 10s, 20s ... capped at 10 minutes."""
    return timedelta(seconds=min(5 * 2 ** (attempt - 1), 600))


class OutboxDispatcher:
    """At-least-once delivery. Each event is claimed with SKIP LOCKED in its own transaction,
    so several workers can run in parallel and a crash simply releases the lock."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        telegram,
        crm: CrmWebhookClient,
        max_attempts: int,
        recordings=None,
    ) -> None:
        self._session_factory = session_factory
        self._telegram = telegram
        self._crm = crm
        self._max_attempts = max_attempts
        self._recordings = recordings  # RecordingFetcher; optional so tests can omit it

    async def process_batch(self, limit: int) -> int:
        handled = 0
        for _ in range(limit):
            if not await self._process_one():
                break
            handled += 1
        return handled

    async def _process_one(self) -> bool:
        async with self._session_factory() as session, session.begin():
            event = await session.scalar(
                select(OutboxEventModel)
                .where(
                    OutboxEventModel.status == OutboxStatus.PENDING,
                    OutboxEventModel.next_attempt_at <= datetime.now(UTC),
                )
                .order_by(OutboxEventModel.next_attempt_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if event is None:
                return False
            try:
                await self._deliver(session, event)
            except PermanentDeliveryError as exc:
                self._fail(event, str(exc))
            except Exception as exc:  # transient: network, 5xx, 429
                event.retry_count += 1
                event.last_error = f"{exc.__class__.__name__}: {exc}"[:1000]
                if event.retry_count >= self._max_attempts:
                    self._fail(event, event.last_error)
                else:
                    event.next_attempt_at = datetime.now(UTC) + backoff(event.retry_count)
                    logger.warning(
                        "outbox_retry id=%s type=%s attempt=%s",
                        event.id,
                        event.event_type,
                        event.retry_count,
                    )
            else:
                event.status = OutboxStatus.PROCESSED
                event.processed_at = datetime.now(UTC)
                logger.info("outbox_delivered id=%s type=%s", event.id, event.event_type)
            return True

    @staticmethod
    def _fail(event: OutboxEventModel, reason: str) -> None:
        event.status = OutboxStatus.FAILED
        event.last_error = reason[:1000]
        logger.error("outbox_failed id=%s type=%s reason=%s", event.id, event.event_type, reason)

    async def _deliver(self, session: AsyncSession, event: OutboxEventModel) -> None:
        match event.event_type:
            case OutboxEventType.HOT_LEAD_ALERT:
                await self._telegram.send_html(
                    event.payload["chat_id"], hot_lead_card(event.payload)
                )
            case OutboxEventType.LIVE_HANDOFF_ALERT:
                await self._telegram.send_html(
                    event.payload["chat_id"], live_handoff_card(event.payload)
                )
            case OutboxEventType.DAILY_REPORT:
                await self._telegram.send_html(
                    event.payload["chat_id"], daily_report_card(event.payload)
                )
            case OutboxEventType.CALLBACK_REQUEST:
                await self._telegram.send_html(
                    event.payload["chat_id"], callback_card(event.payload)
                )
            case OutboxEventType.HOT_LEAD_RECORDING:
                if self._recordings is None:
                    raise PermanentDeliveryError("Recording fetcher not configured")
                audio = await self._recordings.fetch(event.payload["provider_call_id"])
                if audio is None:  # upload can lag the end-of-call report: retry with backoff
                    raise RuntimeError("Recording not ready yet")
                phone = event.payload.get("phone_number", "client")
                contact = event.payload.get("contact_name") or phone
                duration = event.payload.get("duration_seconds")
                tenant_name = event.payload.get("tenant_name", "AI Assistant")
                category = event.payload.get("category", "")
                summary = event.payload.get("summary", "")
                caption_lines = [
                    f"🎧 <b>Запись звонка (MP3)</b> · {tenant_name}",
                    f"👤 <b>Клиент:</b> {contact}",
                    f"📞 <b>Телефон:</b> <code>{phone}</code>",
                ]
                if duration:
                    caption_lines.append(f"⏱ <b>Длительность:</b> {duration} сек")
                if category:
                    caption_lines.append(f"🎯 <b>Статус:</b> {category}")
                if summary:
                    caption_lines.append(f"📝 <b>Резюме:</b> {summary[:300]}")
                caption = "\n".join(caption_lines)

                await self._telegram.send_audio(
                    event.payload["chat_id"],
                    audio,
                    filename=f"call-{phone}.mp3",
                    caption=caption,
                    title=f"Запись звонка · {contact}",
                    performer=f"Алина · {tenant_name}",
                    duration=duration,
                )
            case OutboxEventType.CRM_SYNC:
                # Read URL/secret at delivery time so config fixes apply to queued events.
                row = (
                    await session.execute(
                        select(TenantModel.crm_webhook_url, TenantModel.crm_webhook_secret).where(
                            TenantModel.id == event.tenant_id
                        )
                    )
                ).first()
                if not row or not row.crm_webhook_url:
                    raise PermanentDeliveryError("Tenant has no CRM webhook configured")
                await self._crm.post(
                    row.crm_webhook_url,
                    event.payload,
                    idempotency_key=event.payload.get("event_id") or str(event.id),
                    secret=row.crm_webhook_secret,
                )
            case _:
                raise PermanentDeliveryError(f"Unknown event type {event.event_type}")
