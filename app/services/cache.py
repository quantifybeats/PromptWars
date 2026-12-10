"""Async TTL cache with single-flight de-duplication.

Concurrent callers asking for the same key while a load is in flight await the
same future instead of issuing a second upstream request.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable

from app.services.clock import monotonic
from app.services.metrics import Metrics, Outcome


class TTLCache[V]:
    def __init__(
        self,
        *,
        ttl_seconds: float,
        service: str,
        metrics: Metrics,
        max_entries: int = 2048,
        time_fn: Callable[[], float] = monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._service = service
        self._metrics = metrics
        self._max = max_entries
        self._time = time_fn
        self._data: OrderedDict[str, tuple[float, V]] = OrderedDict()
        self._inflight: dict[str, asyncio.Future[V]] = {}

    def __len__(self) -> int:
        return len(self._data)

    async def get_or_load(self, key: str, loader: Callable[[], Awaitable[V]]) -> V:
        now = self._time()
        hit = self._data.get(key)
        if hit is not None and hit[0] > now:
            self._data.move_to_end(key)
            self._metrics.incr(self._service, Outcome.HIT)
            return hit[1]
        pending = self._inflight.get(key)
        if pending is not None:
            self._metrics.incr(self._service, Outcome.HIT)
            return await asyncio.shield(pending)

        self._metrics.incr(self._service, Outcome.MISS)
        future: asyncio.Future[V] = asyncio.get_running_loop().create_future()
        self._inflight[key] = future
        try:
            value = await loader()
        except BaseException as exc:
            future.set_exception(exc)
            future.exception()  # mark retrieved: waiters re-raise, no "never retrieved" warning
            raise
        finally:
            self._inflight.pop(key, None)
        future.set_result(value)
        self._data[key] = (self._time() + self._ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)
        return value
