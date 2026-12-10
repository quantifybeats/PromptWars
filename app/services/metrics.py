"""Per-process counters for every external call (service x outcome). Counts only: no keys, no PII."""

from __future__ import annotations

from collections import Counter
from enum import StrEnum
from threading import Lock


class Outcome(StrEnum):
    OK = "ok"
    HIT = "hit"
    MISS = "miss"
    ERROR = "error"
    FALLBACK = "fallback"


class Metrics:
    def __init__(self) -> None:
        self._counts: Counter[tuple[str, str]] = Counter()
        self._lock = Lock()

    def incr(self, service: str, outcome: Outcome) -> None:
        with self._lock:
            self._counts[(service, outcome.value)] += 1

    def get(self, service: str, outcome: Outcome) -> int:
        return self._counts[(service, outcome.value)]

    def snapshot(self) -> dict[str, dict[str, int]]:
        with self._lock:
            out: dict[str, dict[str, int]] = {}
            for (service, outcome), n in sorted(self._counts.items()):
                out.setdefault(service, {})[outcome] = n
            return out
