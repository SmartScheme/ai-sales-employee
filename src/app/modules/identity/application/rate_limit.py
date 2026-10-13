import time
from collections import defaultdict, deque


class SlidingWindowLimiter:
    """In-process limiter for login attempts. Per-instance: good enough for a single API
    replica; move to Redis when the API is scaled horizontally."""

    def __init__(self, max_events: int, window_seconds: float) -> None:
        self._max = max_events
        self._window = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def hit(self, key: str) -> bool:
        """Record an event; return False when the key is over its limit."""
        now = time.monotonic()
        q = self._events[key]
        while q and now - q[0] > self._window:
            q.popleft()
        if len(q) >= self._max:
            return False
        q.append(now)
        return True

    def reset(self, key: str) -> None:
        self._events.pop(key, None)


login_limiter = SlidingWindowLimiter(max_events=8, window_seconds=300)
