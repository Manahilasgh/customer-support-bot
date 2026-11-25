"""Simple in-memory sliding-window rate limiter (fine for one server process; use Redis if you scale out)."""
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float):
        self.limit, self.window = limit, window_seconds
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        if len(self._hits) > 20000:   # keep memory bounded
            self._hits = defaultdict(deque, {k: v for k, v in self._hits.items() if v})
        return True
