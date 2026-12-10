"""Token bucket used for inbound POST rate limiting and outbound provider quotas."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable

from app.services.clock import monotonic


class TokenBucket:
    def __init__(
        self,
        *,
        rate_per_sec: float,
        capacity: int,
        time_fn: Callable[[], float] = monotonic,
    ) -> None:
        if rate_per_sec <= 0 or capacity <= 0:
            raise ValueError("rate and capacity must be positive")
        self._rate = rate_per_sec
        self._capacity = float(capacity)
        self._tokens = float(capacity)
        self._time = time_fn
        self._last = time_fn()

    def _refill(self) -> None:
        now = self._time()
        self._tokens = min(self._capacity, self._tokens + (now - self._last) * self._rate)
        self._last = now

    def try_acquire(self) -> bool:
        self._refill()
        if self._tokens >= 1:
            self._tokens -= 1
            return True
        return False

    def wait_time(self) -> float:
        self._refill()
        return 0.0 if self._tokens >= 1 else (1 - self._tokens) / self._rate

    async def acquire(self, max_wait: float) -> bool:
        """Wait up to ``max_wait`` seconds for a token; False if it would take longer."""
        wait = self.wait_time()
        if wait > max_wait:
            return False
        if wait > 0:
            await asyncio.sleep(wait)
        return self.try_acquire()


class KeyedRateLimiter:
    """One bucket per client key (bounded number of keys)."""

    def __init__(self, *, per_minute: int, burst: int, max_keys: int = 10_000) -> None:
        self._rate = per_minute / 60.0
        self._burst = burst
        self._max = max_keys
        self._buckets: OrderedDict[str, TokenBucket] = OrderedDict()

    def allow(self, key: str) -> bool:
        """LRU-bounded: an attacker rotating keys evicts the *least recently active* buckets,
        so a client that keeps sending stays tracked."""
        bucket = self._buckets.get(key)
        if bucket is None:
            if len(self._buckets) >= self._max:
                self._buckets.popitem(last=False)
            bucket = self._buckets[key] = TokenBucket(rate_per_sec=self._rate, capacity=self._burst)
        else:
            self._buckets.move_to_end(key)
        return bucket.try_acquire()
