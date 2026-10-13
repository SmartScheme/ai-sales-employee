from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class CallingWindow:
    """Local-time window in which we may dial (respecting the customer's day)."""

    start: time
    end: time
    timezone: str

    def is_open(self, now_utc: datetime) -> bool:
        local = now_utc.astimezone(ZoneInfo(self.timezone)).time()
        if self.start <= self.end:
            return self.start <= local < self.end
        return local >= self.start or local < self.end  # window crosses midnight


# Outcomes worth another attempt; anything else (a real conversation) is final.
RETRYABLE_OUTCOMES = frozenset({"NO_ANSWER", "BUSY", "VOICEMAIL", "FAILED"})


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int
    retry_delay: timedelta

    def next_attempt(self, outcome: str, attempts_made: int, now: datetime) -> datetime | None:
        """When to call again, or None if the contact is finished."""
        if outcome in RETRYABLE_OUTCOMES and attempts_made < self.max_attempts:
            return now + self.retry_delay
        return None
