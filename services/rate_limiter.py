"""Lightweight thread-safe per-IP sliding-window rate limiter."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


def parse_rate_limit(expr: str) -> tuple[int, int]:
    """Parse expressions like '30/minute', '10/second', '200/hour' into (limit, window_seconds)."""
    raw = (expr or "30/minute").strip().lower()
    if "/" not in raw:
        return 30, 60
    count_part, unit_part = raw.split("/", 1)
    try:
        limit = max(1, int(count_part.strip()))
    except ValueError:
        limit = 30

    unit = unit_part.strip()
    if unit in {"s", "sec", "second", "seconds"}:
        window = 1
    elif unit in {"h", "hr", "hour", "hours"}:
        window = 3600
    elif unit in {"d", "day", "days"}:
        window = 86400
    else:
        window = 60
    return limit, window


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter keyed by client identifier and route scope."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def is_allowed(self, key: str, rate_expr: str) -> tuple[bool, int]:
        """Check and record a request. Returns (allowed, retry_after_seconds)."""
        limit, window = parse_rate_limit(rate_expr)
        now = time.monotonic()
        cutoff = now - window

        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(bucket[0] + window - now) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear all rate-limit buckets (useful in automated tests)."""
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()
