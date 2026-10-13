from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class CallDirection(StrEnum):
    INBOUND = "INBOUND"
    OUTBOUND = "OUTBOUND"


class CallStatus(StrEnum):
    INITIATED = "INITIATED"
    RINGING = "RINGING"
    ANSWERED = "ANSWERED"
    NO_ANSWER = "NO_ANSWER"
    BUSY = "BUSY"
    VOICEMAIL = "VOICEMAIL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"

    @property
    def is_terminal(self) -> bool:
        return self in _TERMINAL


_TERMINAL = frozenset(
    {
        CallStatus.NO_ANSWER,
        CallStatus.BUSY,
        CallStatus.VOICEMAIL,
        CallStatus.COMPLETED,
        CallStatus.FAILED,
    }
)

# Status updates can arrive out of order; we only ever move forward.
_RANK = {
    CallStatus.INITIATED: 0,
    CallStatus.RINGING: 1,
    CallStatus.ANSWERED: 2,
}


def can_transition(current: CallStatus, new: CallStatus) -> bool:
    if current.is_terminal:
        return False
    if new.is_terminal:
        return True
    return _RANK[new] > _RANK[current]


_NOT_ANSWERED_REASONS = {
    "customer-did-not-answer": CallStatus.NO_ANSWER,
    "customer-busy": CallStatus.BUSY,
    "voicemail": CallStatus.VOICEMAIL,
}
_ANSWERED_REASONS = {
    "customer-ended-call",
    "assistant-ended-call",
    "assistant-said-end-call-phrase",
    "assistant-forwarded-call",
    "silence-timed-out",
    "exceeded-max-duration",
}


def status_from_ended_reason(ended_reason: str | None, has_user_speech: bool) -> CallStatus:
    """Map Vapi's endedReason to our terminal status.

    A call only counts as answered if the customer actually said something; unknown reasons
    fall back on that evidence.
    """
    reason = (ended_reason or "").lower()
    if reason in _NOT_ANSWERED_REASONS:
        return _NOT_ANSWERED_REASONS[reason]
    if has_user_speech:
        return CallStatus.COMPLETED
    if reason in _ANSWERED_REASONS:
        # Line connected but the customer never spoke (silence, instant hang-up, dead mic):
        # there is nothing to qualify, and it is worth another attempt.
        return CallStatus.NO_ANSWER
    if "busy" in reason:
        return CallStatus.BUSY
    if "did-not-answer" in reason or "no-answer" in reason:
        return CallStatus.NO_ANSWER
    return CallStatus.FAILED


@dataclass(frozen=True, slots=True)
class CallOutcome:
    """Normalised end-of-call data, independent of the voice provider's payload shape."""

    provider_call_id: str
    status: CallStatus
    ended_reason: str | None
    duration_seconds: int
    recording_url: str | None
    transcript: list[dict[str, str]]
    summary: str | None
    structured_data: dict | None
    raw_structured_data: dict | None
    ai_score: int | None
    ended_at: datetime | None
    cost_usd: float | None

    @property
    def was_answered(self) -> bool:
        return self.status == CallStatus.COMPLETED


@dataclass(frozen=True, slots=True)
class CallSessionRef:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    phone_number: str
    status: CallStatus
