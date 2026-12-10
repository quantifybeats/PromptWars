"""Append-only, hash-chained audit log (pure functions).

``hash = SHA-256(canonical_json(event fields except hash))`` and every event stores
the previous event's hash, so editing or deleting any past event breaks
``verify_chain`` from that point on.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.models import AuditEvent

GENESIS_HASH = "0" * 64


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def sha256_hex(data: Any) -> str:
    return hashlib.sha256(canonical_json(data).encode()).hexdigest()


def _event_hash(fields: dict[str, Any]) -> str:
    return sha256_hex({k: v for k, v in fields.items() if k != "hash"})


def build_event(
    prev: AuditEvent | None,
    *,
    timestamp: datetime,
    actor: str,
    action: str,
    entity_id: str,
    inputs: Any,
    outcome: str,
    reason: str,
) -> AuditEvent:
    fields: dict[str, Any] = {
        "seq": 0 if prev is None else prev.seq + 1,
        "timestamp": timestamp.isoformat(),
        "actor": actor[:64],
        "action": action[:64],
        "entity_id": entity_id[:64],
        "inputs_hash": sha256_hex(inputs),
        "outcome": outcome[:64],
        "reason": reason[:300],
        "prev_hash": GENESIS_HASH if prev is None else prev.hash,
        "hash": GENESIS_HASH,  # placeholder, replaced below
    }
    draft = AuditEvent.model_validate_json(canonical_json(fields))
    # Hash the *serialised* form so verification (which re-serialises) sees identical bytes.
    return draft.model_copy(update={"hash": _event_hash(draft.model_dump(mode="json"))})


def verify_chain(events: Sequence[AuditEvent]) -> int | None:
    """Return the index of the first broken event, or ``None`` if the chain is intact."""
    prev_hash = GENESIS_HASH if not events or events[0].seq == 0 else events[0].prev_hash
    for i, ev in enumerate(events):
        fields = ev.model_dump(mode="json")
        if ev.prev_hash != prev_hash or _event_hash(fields) != ev.hash:
            return i
        if i and ev.seq != events[i - 1].seq + 1:
            return i
        prev_hash = ev.hash
    return None
