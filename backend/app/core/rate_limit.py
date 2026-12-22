"""A small in-process sliding-window rate limiter.

Good enough for a single-instance MVP. For horizontal scaling replace it with a
shared store (Redis) - the interface is a single ``check(key)`` call.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from app.core.errors import RateLimitError


class SlidingWindowRateLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        if self.limit <= 0:
            return
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                retry_after = max(1, int(self.window - (now - hits[0])))
                raise RateLimitError(
                    "Too many requests, please slow down",
                    details={"retry_after_seconds": retry_after},
                )
            hits.append(now)
