"""Live repository on Cloud Firestore (``google.cloud.firestore.AsyncClient``).

Layout (one document per entity unless noted):

* ``depots/{id}``, ``vehicles/{id}``, ``orders/{id}`` — the model as JSON-mode maps.
* ``hazards/current`` — the whole current hazard set as one compact JSON string (one read, one write;
  Firestore also forbids the nested arrays a polygon ring would need).
* ``audit/{seq:012d}`` — append-only; ``create()`` makes a duplicate ``seq`` fail atomically.
* ``reservations/{order_id}`` — written in the same transaction as the depot's stock decrement.
* ``idempotency/{sha256(key)}`` — create-if-absent.

Doc <-> model conversion lives in small pure functions; queries use the client's query builder only.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

from google.api_core.exceptions import Aborted, AlreadyExists
from google.cloud.firestore import AsyncClient, AsyncTransaction, DocumentSnapshot, Query, async_transactional
from pydantic import BaseModel, TypeAdapter

from app.models import AuditEvent, Depot, DispatchOrder, HazardZone, SupplyItem, Vehicle
from app.services.metrics import Metrics, Outcome
from app.services.protocols import ConflictError, StateSnapshot
from app.services.seed import seed_depots, seed_vehicles

SERVICE = "firestore"
DEPOTS, VEHICLES, ORDERS, HAZARDS, AUDIT = "depots", "vehicles", "orders", "hazards", "audit"
RESERVATIONS, IDEMPOTENCY = "reservations", "idempotency"
HAZARDS_DOC = "current"
BATCH_LIMIT = 500  # Firestore's maximum writes per batch / transaction commit
MAX_HAZARD_DOC_BYTES = 900_000  # stay under Firestore's 1 MiB document limit

_HAZARD_LIST: TypeAdapter[list[HazardZone]] = TypeAdapter(list[HazardZone])


# --- Pure conversions ------------------------------------------------------------------------------


def to_doc(model: BaseModel) -> dict[str, Any]:
    """Model -> Firestore map (JSON types only: enums as values, datetimes as ISO-8601 strings)."""
    return model.model_dump(mode="json")


def from_doc[M: BaseModel](cls: type[M], data: dict[str, Any] | None) -> M:
    """Firestore map -> validated model (lax mode, so ISO strings parse back into datetimes)."""
    return cls.model_validate(data, strict=False)


def snapshot_data(snap: DocumentSnapshot[Any]) -> dict[str, Any] | None:
    """The document's fields, or None if it does not exist."""
    return snap.to_dict() if snap.exists else None


def audit_doc_id(seq: int) -> str:
    """Zero-padded so lexicographic document order equals ``seq`` order."""
    return f"{seq:012d}"


def idempotency_doc_id(key: str) -> str:
    """Client keys are arbitrary text; a digest is always a valid, fixed-length document id."""
    return hashlib.sha256(key.encode()).hexdigest()


def hazards_to_doc(hazards: Sequence[HazardZone]) -> dict[str, Any]:
    payload = _HAZARD_LIST.dump_json(list(hazards)).decode()
    if len(payload) > MAX_HAZARD_DOC_BYTES:
        raise ValueError(f"hazard set too large for one document ({len(payload)} bytes)")
    return {"count": len(hazards), "json": payload}


def hazards_from_doc(data: dict[str, Any] | None) -> list[HazardZone]:
    if not data:
        return []
    return _HAZARD_LIST.validate_json(data["json"], strict=False)


def stock_after_reserve(depot: Depot, items: dict[SupplyItem, int]) -> dict[str, int]:
    """New stock map after taking ``items``; ``ConflictError`` if any item is short."""
    if any(depot.stock.get(i, 0) < q for i, q in items.items()):
        raise ConflictError(f"insufficient stock at {depot.id}")
    return {i.value: depot.stock.get(i, 0) - items.get(i, 0) for i in depot.stock}


def stock_after_release(depot: Depot, items: dict[SupplyItem, int]) -> dict[str, int]:
    """New stock map after returning ``items``."""
    return {i.value: depot.stock.get(i, 0) + items.get(i, 0) for i in set(depot.stock) | set(items)}


def reservation_doc(depot_id: str, items: dict[SupplyItem, int], *, released: bool) -> dict[str, Any]:
    return {"depot_id": depot_id, "items": {i.value: q for i, q in items.items()}, "released": released}


def reservation_items(data: dict[str, Any]) -> dict[SupplyItem, int]:
    return {SupplyItem(k): int(v) for k, v in data["items"].items()}


# --- Repository ------------------------------------------------------------------------------------


class FirestoreRepository:
    """``Repository`` with the same semantics as ``InMemoryRepository``, persisted in Firestore."""

    def __init__(self, client: AsyncClient, metrics: Metrics) -> None:
        self._db = client
        self._metrics = metrics

    @asynccontextmanager
    async def _track(self) -> AsyncIterator[None]:
        """Count one Firestore operation: ``ok`` if it completed (a ``ConflictError`` is a business
        answer, not an outage), ``error`` on anything else."""
        try:
            yield
        except ConflictError:
            self._metrics.incr(SERVICE, Outcome.OK)
            raise
        except Exception:
            self._metrics.incr(SERVICE, Outcome.ERROR)
            raise
        self._metrics.incr(SERVICE, Outcome.OK)

    async def _transact[T](self, fn: Callable[[AsyncTransaction], Awaitable[T]]) -> T:
        """Run ``fn`` in a retried transaction; persistent contention becomes ``ConflictError``."""
        try:
            return await async_transactional(fn)(self._db.transaction())
        except ValueError as exc:
            if isinstance(exc.__cause__, Aborted):
                raise ConflictError("transaction contention, try again") from exc
            raise

    # reads -----------------------------------------------------------------------------------------

    async def load_state(self, orders_limit: int | None = None) -> StateSnapshot:
        all_orders = self._db.collection(ORDERS)
        # Dashboard: newest N only, so reads stay bounded; planners read every order.
        orders_query = (
            all_orders.order_by("created_at", direction=Query.DESCENDING).limit(orders_limit)
            if orders_limit is not None
            else all_orders
        )
        async with self._track():
            depots, vehicles, orders, hazards = await asyncio.gather(
                self._db.collection(DEPOTS).get(),
                self._db.collection(VEHICLES).get(),
                orders_query.get(),
                self._db.collection(HAZARDS).document(HAZARDS_DOC).get(),
            )
            return StateSnapshot(
                [from_doc(Depot, s.to_dict()) for s in depots],
                [from_doc(Vehicle, s.to_dict()) for s in vehicles],
                [from_doc(DispatchOrder, s.to_dict()) for s in orders],
                hazards_from_doc(snapshot_data(hazards)),
            )

    async def list_depots(self) -> list[Depot]:
        async with self._track():
            return [from_doc(Depot, s.to_dict()) for s in await self._db.collection(DEPOTS).get()]

    async def list_vehicles(self) -> list[Vehicle]:
        async with self._track():
            return [from_doc(Vehicle, s.to_dict()) for s in await self._db.collection(VEHICLES).get()]

    async def get_order(self, order_id: str) -> DispatchOrder | None:
        async with self._track():
            data = snapshot_data(await self._db.collection(ORDERS).document(order_id).get())
            return None if data is None else from_doc(DispatchOrder, data)

    async def last_audit(self) -> AuditEvent | None:
        events = await self._audit_tail(1)
        return events[-1] if events else None

    async def list_audit(self, limit: int) -> list[AuditEvent]:
        return await self._audit_tail(limit)

    async def _audit_tail(self, limit: int) -> list[AuditEvent]:
        """Newest ``limit`` events in chronological order (one ordered, limited query)."""
        if limit <= 0:
            return []
        async with self._track():
            query = self._db.collection(AUDIT).order_by("seq", direction=Query.DESCENDING).limit(limit)
            return [from_doc(AuditEvent, s.to_dict()) for s in reversed(await query.get())]

    async def get_idempotent(self, key: str) -> str | None:
        async with self._track():
            snap = await self._db.collection(IDEMPOTENCY).document(idempotency_doc_id(key)).get()
            data = snapshot_data(snap)
            return None if data is None else str(data["request_id"])

    # writes ----------------------------------------------------------------------------------------

    async def _set_all(self, collection: str, models: Sequence[Depot | Vehicle | DispatchOrder]) -> None:
        coll = self._db.collection(collection)
        for start in range(0, len(models), BATCH_LIMIT):
            batch = self._db.batch()
            for m in models[start : start + BATCH_LIMIT]:
                batch.set(coll.document(m.id), to_doc(m))
            await batch.commit()

    async def save_orders(self, orders: Sequence[DispatchOrder]) -> None:
        async with self._track():
            await self._set_all(ORDERS, orders)

    async def save_vehicles(self, vehicles: Sequence[Vehicle]) -> None:
        async with self._track():
            await self._set_all(VEHICLES, vehicles)

    async def save_hazards(self, hazards: Sequence[HazardZone]) -> None:
        async with self._track():
            await self._db.collection(HAZARDS).document(HAZARDS_DOC).set(hazards_to_doc(hazards))

    async def append_audit(self, event: AuditEvent) -> None:
        """Verify ``prev_hash`` against the stored predecessor, then ``create()`` (fails if seq is taken)."""
        coll = self._db.collection(AUDIT)
        async with self._track():
            if event.seq > 0:
                prev = snapshot_data(await coll.document(audit_doc_id(event.seq - 1)).get())
                if prev is None or prev.get("hash") != event.prev_hash:
                    raise ConflictError("audit chain conflict")
            try:
                await coll.document(audit_doc_id(event.seq)).create(to_doc(event))
            except AlreadyExists as exc:
                raise ConflictError("audit chain conflict") from exc

    async def put_idempotent(self, key: str, request_id: str) -> None:
        async with self._track():
            try:
                await (
                    self._db.collection(IDEMPOTENCY)
                    .document(idempotency_doc_id(key))
                    .create({"request_id": request_id})
                )
            except AlreadyExists:
                return  # first writer wins, like dict.setdefault

    async def reserve_stock(self, order_id: str, depot_id: str, items: dict[SupplyItem, int]) -> bool:
        res_ref = self._db.collection(RESERVATIONS).document(order_id)
        depot_ref = self._db.collection(DEPOTS).document(depot_id)

        async def run(tx: AsyncTransaction) -> bool:
            snaps = {
                s.reference.path: s async for s in self._db.get_all([res_ref, depot_ref], transaction=tx)
            }
            if snaps[res_ref.path].exists:
                return False
            depot_snap = snaps[depot_ref.path]
            if not depot_snap.exists:
                raise ConflictError(f"unknown depot {depot_id}")
            depot = from_doc(Depot, depot_snap.to_dict())
            tx.update(depot_ref, {"stock": stock_after_reserve(depot, items)})
            tx.create(res_ref, reservation_doc(depot_id, items, released=False))
            return True

        async with self._track():
            return await self._transact(run)

    async def release_stock(self, order_id: str) -> None:
        res_ref = self._db.collection(RESERVATIONS).document(order_id)

        async def run(tx: AsyncTransaction) -> None:
            data = snapshot_data(await res_ref.get(transaction=tx))
            if data is None or data["released"]:
                return
            depot_ref = self._db.collection(DEPOTS).document(data["depot_id"])
            depot = from_doc(Depot, (await depot_ref.get(transaction=tx)).to_dict())
            tx.update(depot_ref, {"stock": stock_after_release(depot, reservation_items(data))})
            tx.update(res_ref, {"released": True})

        async with self._track():
            await self._transact(run)

    # bootstrap -------------------------------------------------------------------------------------

    async def seed_if_empty(self) -> bool:
        """Create the demo depots and fleet if ``depots`` is empty. True if this call seeded."""
        async with self._track():
            if await self._db.collection(DEPOTS).limit(1).get():
                return False
            batch = self._db.batch()
            for d in seed_depots():
                batch.create(self._db.collection(DEPOTS).document(d.id), to_doc(d))
            for v in seed_vehicles():
                batch.create(self._db.collection(VEHICLES).document(v.id), to_doc(v))
            try:
                await batch.commit()
            except AlreadyExists:
                return False  # another instance seeded first
            return True
