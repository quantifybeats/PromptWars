"""Serialises audit appends so every event extends the hash chain exactly once."""

from __future__ import annotations

import asyncio
from typing import Any

from app.models import AuditEvent
from app.services.protocols import Clock, ConflictError, Repository
from app.tools.audit import build_event


class AuditLog:
    def __init__(self, repo: Repository, clock: Clock, *, max_attempts: int = 3) -> None:
        self._repo = repo
        self._clock = clock
        self._lock = asyncio.Lock()
        self._attempts = max_attempts

    async def record(
        self, *, actor: str, action: str, entity_id: str, inputs: Any, outcome: str, reason: str
    ) -> AuditEvent:
        async with self._lock:
            for attempt in range(self._attempts):
                prev = await self._repo.last_audit()
                event = build_event(
                    prev,
                    timestamp=self._clock.now(),
                    actor=actor,
                    action=action,
                    entity_id=entity_id,
                    inputs=inputs,
                    outcome=outcome,
                    reason=reason,
                )
                try:
                    await self._repo.append_audit(event)
                except ConflictError:
                    # Another instance appended first: re-read the head and retry.
                    if attempt == self._attempts - 1:
                        raise
                    continue
                return event
        raise AssertionError("unreachable")  # pragma: no cover
