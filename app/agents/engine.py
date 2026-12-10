"""SwarmEngine: the application service behind the API.

* ``submit``   — idempotent relief-request intake -> dispatch workflow.
* ``approve`` / ``reject`` — human-in-the-loop decisions (audited).
* ``tick``     — advance the simulation: refresh hazards, move trucks, and re-route
  ONLY vehicles whose remaining path now crosses a hazard (never on a timer).
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.agents.coordinator import ACTOR, run_dispatch
from app.agents.deps import SwarmDeps
from app.agents.gather import get_hazards
from app.models import (
    DispatchOrder,
    DispatchResult,
    LatLng,
    OrderStatus,
    ReliefRequest,
    ReliefRequestIn,
    RoutePlan,
    RouteStatus,
    Vehicle,
    VehicleStatus,
)
from app.services.protocols import ConflictError
from app.tools.audit import sha256_hex
from app.tools.geo import haversine_km, line_of
from app.tools.hazards import HazardIndex
from app.tools.routing import plan_multi_leg

_RESULT_CACHE = 256


class OrderNotFoundError(LookupError):
    pass


class OrderStateError(RuntimeError):
    """The order cannot make the requested transition (message is safe to show)."""


class BusyError(RuntimeError):
    """Dispatch capacity is saturated; the client should retry later (HTTP 503)."""


class TooManyPendingError(RuntimeError):
    """Too many orders await humans; new intake pauses until they are handled (HTTP 429)."""


class IdempotencyConflictError(RuntimeError):
    """The Idempotency-Key was already used with a different body, or its result has expired."""


@dataclass(frozen=True, slots=True)
class TickReport:
    now: str
    hazards: int
    moved: int
    delivered: int
    rerouted: int
    held: int


def advance_along(
    path: tuple[LatLng, ...], start_index: int, start: LatLng, km: float
) -> tuple[LatLng, int, bool]:
    """Move ``km`` along ``path`` from ``start`` (between vertex ``start_index`` and the next).

    Returns ``(new_location, last_passed_vertex_index, arrived)``.
    """
    here, idx, left = start, start_index, km
    while idx + 1 < len(path):
        nxt = path[idx + 1]
        seg = haversine_km(here, nxt)
        if seg > left:
            f = left / seg if seg else 0.0
            return (
                LatLng(lat=here.lat + (nxt.lat - here.lat) * f, lng=here.lng + (nxt.lng - here.lng) * f),
                idx,
                False,
            )
        left -= seg
        here, idx = nxt, idx + 1
    return path[-1], len(path) - 1, True


def remaining_path(route: RoutePlan, vehicle: Vehicle) -> tuple[LatLng, ...]:
    return (vehicle.location, *route.path[vehicle.progress_index + 1 :])


def remaining_stops(route: RoutePlan, vehicle: Vehicle) -> list[LatLng]:
    return [route.path[i] for i in route.stop_indices if i > vehicle.progress_index]


class SwarmEngine:
    def __init__(self, deps: SwarmDeps, *, advance_clock: Callable[[timedelta], None] | None = None) -> None:
        self.deps = deps
        self._advance_clock = advance_clock  # only set in simulation
        self._results: OrderedDict[str, DispatchResult] = OrderedDict()
        self._inflight: dict[str, asyncio.Task[DispatchResult]] = {}
        self._lock = deps.state_lock  # serialises state commits; planning + LLM run outside it
        self._slots = asyncio.Semaphore(deps.settings.max_concurrent_dispatches)
        self._last_tick: datetime | None = None

    # --- intake -------------------------------------------------------------------------------

    async def submit(self, body: ReliefRequestIn, idempotency_key: str | None = None) -> DispatchResult:
        """Dispatch a request. With an ``Idempotency-Key`` the same body returns the same result;
        a different body under a used key is a conflict (never silently replayed)."""
        if idempotency_key is None:
            return await self._dispatch(body)
        fingerprint = sha256_hex(body.model_dump(mode="json"))
        known = await self.deps.repo.get_idempotent(idempotency_key)
        if known is not None:
            request_id, _, stored_fp = known.partition("|")
            if stored_fp != fingerprint:
                raise IdempotencyConflictError("Idempotency-Key reused with a different body")
            if request_id in self._results:
                return self._results[request_id]
            raise IdempotencyConflictError(f"request {request_id} already processed; see /api/state")
        task = self._inflight.get(idempotency_key)
        if task is None:
            task = asyncio.ensure_future(self._dispatch(body, idempotency_key, fingerprint))
            self._inflight[idempotency_key] = task
            task.add_done_callback(lambda _: self._inflight.pop(idempotency_key, None))
        return await asyncio.shield(task)

    async def _dispatch(
        self, body: ReliefRequestIn, idempotency_key: str | None = None, fingerprint: str = ""
    ) -> DispatchResult:
        if self._slots.locked():
            raise BusyError("dispatch capacity full")
        async with self._slots:
            deps = self.deps
            orders = (await deps.repo.load_state()).orders
            pending = sum(1 for o in orders if o.status is OrderStatus.PENDING_HUMAN_APPROVAL)
            if pending >= deps.settings.max_pending_orders:
                raise TooManyPendingError(f"{pending} orders await approval")
            request = ReliefRequest(**dict(body), id=deps.new_id("REQ"), created_at=deps.clock.now())
            await deps.audit.record(
                actor="api",
                action="REQUEST_RECEIVED",
                entity_id=request.id,
                inputs=request.model_dump(mode="json"),
                outcome="ACCEPTED",
                reason=f"{request.total_units} units, priority {request.priority.value}",
            )
            result = await run_dispatch(deps, request)
            if idempotency_key is not None:
                await deps.repo.put_idempotent(idempotency_key, f"{request.id}|{fingerprint}")
            self._results[request.id] = result
            while len(self._results) > _RESULT_CACHE:
                self._results.popitem(last=False)
            return result

    # --- human in the loop -------------------------------------------------------------------------

    async def _order(self, order_id: str) -> DispatchOrder:
        order = await self.deps.repo.get_order(order_id)
        if order is None:
            raise OrderNotFoundError(order_id)
        return order

    async def approve(self, order_id: str, actor: str) -> DispatchOrder:
        async with self._lock:
            order = await self._order(order_id)
            if order.status is not OrderStatus.PENDING_HUMAN_APPROVAL:
                raise OrderStateError(f"order is {order.status.value}, not pending approval")
            vehicles = {v.id: v for v in await self.deps.repo.list_vehicles()}
            vehicle = vehicles.get(order.vehicle_id or "")
            if vehicle is None or vehicle.status is VehicleStatus.EN_ROUTE:
                raise OrderStateError("no free vehicle is assigned; resubmit the request to re-plan")
            # Re-check safety now: a human approves thresholds, never an unsafe route.
            route = await self._replan_for(order, vehicle)
            if route is None:
                await self._audit(actor, "APPROVE_BLOCKED", order, "NO_SAFE_ROUTE", "still no safe route")
                raise OrderStateError("still no safe route; order stays pending")
            # All loads on the same truck trip move together, so approve them as one group.
            all_orders = (await self.deps.repo.load_state()).orders
            group = [
                o
                for o in all_orders
                if o.request_id == order.request_id
                and o.vehicle_id == order.vehicle_id
                and o.status is OrderStatus.PENDING_HUMAN_APPROVAL
            ]
            now = self.deps.clock.now()
            approved: list[DispatchOrder] = []
            newly_reserved: list[str] = []
            for o in group:
                try:
                    if await self.deps.repo.reserve_stock(o.id, o.depot_id, dict(o.items)):
                        newly_reserved.append(o.id)
                except ConflictError as exc:
                    # All-or-nothing: undo only what this approval reserved (commit-time
                    # reservations of still-pending orders stay in place).
                    for reserved_id in newly_reserved:
                        await self.deps.repo.release_stock(reserved_id)
                    raise OrderStateError("depot no longer has the stock for this order") from exc
                approved.append(
                    o.model_copy(
                        update={
                            "status": OrderStatus.DISPATCHED,
                            "route": route,
                            "reason": f"approved by {actor}",
                            "updated_at": now,
                        }
                    )
                )
            await self.deps.repo.save_orders(approved)
            await self.deps.repo.save_vehicles(
                [
                    vehicle.model_copy(
                        update={"status": VehicleStatus.EN_ROUTE, "route_id": route.id, "progress_index": 0}
                    )
                ]
            )
            for o in approved:
                await self._audit(actor, "APPROVED", o, "DISPATCHED", "human approval")
            return next(o for o in approved if o.id == order.id)

    async def reject(self, order_id: str, actor: str) -> DispatchOrder:
        async with self._lock:
            order = await self._order(order_id)
            if order.status is not OrderStatus.PENDING_HUMAN_APPROVAL:
                raise OrderStateError(f"order is {order.status.value}, not pending approval")
            await self.deps.repo.release_stock(order.id)
            updated = order.model_copy(
                update={
                    "status": OrderStatus.REJECTED,
                    "reason": f"rejected by {actor}",
                    "updated_at": self.deps.clock.now(),
                }
            )
            await self.deps.repo.save_orders([updated])
            if order.vehicle_id:
                vehicles = {v.id: v for v in await self.deps.repo.list_vehicles()}
                held = vehicles.get(order.vehicle_id)
                if held is not None and held.status is VehicleStatus.HELD:
                    await self.deps.repo.save_vehicles(
                        [
                            held.model_copy(
                                update={"status": VehicleStatus.IDLE, "route_id": None, "progress_index": 0}
                            )
                        ]
                    )
            await self._audit(actor, "REJECTED", updated, "REJECTED", "human rejection, stock released")
            return updated

    async def _expire_pending(self, orders: list[DispatchOrder], now: datetime) -> list[DispatchOrder]:
        """Pending orders older than ``PENDING_TTL_HOURS`` are rejected and their stock released,
        so unattended or abusive submissions cannot lock depot stock forever."""
        ttl = timedelta(hours=self.deps.settings.pending_ttl_hours)
        expired = [
            o for o in orders if o.status is OrderStatus.PENDING_HUMAN_APPROVAL and now - o.created_at > ttl
        ]
        if not expired:
            return orders
        updated = {
            o.id: o.model_copy(
                update={
                    "status": OrderStatus.REJECTED,
                    "reason": "expired awaiting approval",
                    "updated_at": now,
                }
            )
            for o in expired
        }
        for o in expired:
            await self.deps.repo.release_stock(o.id)
            await self._audit("monitor", "EXPIRED", updated[o.id], "REJECTED", "pending TTL elapsed")
        await self.deps.repo.save_orders(list(updated.values()))
        held = {o.vehicle_id for o in expired if o.vehicle_id}
        vehicles = [v for v in await self.deps.repo.list_vehicles() if v.id in held]
        await self.deps.repo.save_vehicles(
            [
                v.model_copy(update={"status": VehicleStatus.IDLE, "route_id": None, "progress_index": 0})
                for v in vehicles
                if v.status is VehicleStatus.HELD
            ]
        )
        return [updated.get(o.id, o) for o in orders]

    async def _replan_for(self, order: DispatchOrder, vehicle: Vehicle) -> RoutePlan | None:
        # Fresh weather (cached by the provider), not stored hazards: approval must never rely
        # on zones that expired because nothing refreshed them.
        index = self.deps.hazard_index(await get_hazards(self.deps), self.deps.clock.now())
        if order.route is not None and vehicle.status is VehicleStatus.HELD:
            stops = remaining_stops(order.route, vehicle) or [order.destination]
        else:
            depot = next(d for d in await self.deps.repo.list_depots() if d.id == order.depot_id)
            stops = [depot.location, order.destination]
        decision = await plan_multi_leg(
            vehicle.location,
            stops,
            index=index,
            provider=self.deps.router,
            limits=self.deps.limits,
            plan_id=self.deps.new_id("RT"),
        )
        return decision.route if decision.status is RouteStatus.OK else None

    async def _audit(self, actor: str, action: str, order: DispatchOrder, outcome: str, reason: str) -> None:
        await self.deps.audit.record(
            actor=actor[:64],
            action=action,
            entity_id=order.id,
            inputs={"order": order.id, "status": order.status.value},
            outcome=outcome,
            reason=reason,
        )

    # --- re-planning loop ------------------------------------------------------------------------------

    async def maybe_monitor(self) -> TickReport | None:
        """Live heartbeat: refresh weather, advance trucks by elapsed time and re-plan at most
        once per ``MONITOR_INTERVAL_SECONDS``. Driven by UI polls (Cloud Run scales to zero, so
        there is no always-on loop); simulation advances only on explicit ticks."""
        if self._advance_clock is not None or self._lock.locked():
            return None
        last = self._last_tick
        interval = timedelta(seconds=self.deps.settings.monitor_interval_seconds)
        if last is not None and self.deps.clock.now() - last < interval:
            return None
        return await self.tick()

    async def tick(self) -> TickReport:
        """One monitoring step. In simulation the clock jumps ``SIM_TICK_MINUTES``; live, trucks
        advance by the real time elapsed since the last step (dead reckoning at fleet speed).
        Expires stale pending orders and re-routes only vehicles whose remaining path meets a
        hazard."""
        async with self._lock:
            deps = self.deps
            if self._advance_clock is not None:
                minutes = float(deps.settings.sim_tick_minutes)
                self._advance_clock(timedelta(minutes=minutes))
                now = deps.clock.now()
            else:
                now = deps.clock.now()
                elapsed = (now - self._last_tick).total_seconds() / 60 if self._last_tick else 0.0
                minutes = min(max(elapsed, 0.0), 120.0)
            self._last_tick = now
            hazards = await get_hazards(deps)
            await deps.repo.save_hazards(hazards)
            index = deps.hazard_index(hazards, now)
            state = await deps.repo.load_state()
            vehicles, orders = state.vehicles, await self._expire_pending(state.orders, now)
            routes = {o.route.id: o.route for o in orders if o.route and o.status is OrderStatus.DISPATCHED}
            moved = delivered = rerouted = held = 0
            km = deps.settings.vehicle_speed_kmh * minutes / 60
            new_vehicles: list[Vehicle] = []
            new_orders: list[DispatchOrder] = []
            for current in sorted(vehicles, key=lambda x: x.id):
                route = routes.get(current.route_id or "")
                if current.status is not VehicleStatus.EN_ROUTE or route is None:
                    continue
                mine = [
                    o for o in orders if o.vehicle_id == current.id and o.route and o.route.id == route.id
                ]
                loc, idx, arrived = advance_along(route.path, current.progress_index, current.location, km)
                v = current.model_copy(update={"location": loc, "progress_index": idx})
                moved += 1
                if arrived:
                    delivered += len(mine)
                    new_vehicles.append(
                        v.model_copy(
                            update={"status": VehicleStatus.IDLE, "route_id": None, "progress_index": 0}
                        )
                    )
                    new_orders += [
                        o.model_copy(update={"status": OrderStatus.DELIVERED, "updated_at": now})
                        for o in mine
                    ]
                    for o in mine:
                        await self._audit(ACTOR, "DELIVERED", o, "DELIVERED", "vehicle reached destination")
                    continue
                if not index.intersects(line_of(remaining_path(route, v))):
                    new_vehicles.append(v)
                    continue
                v2, o2, ok = await self._reroute(v, route, mine, index)
                if ok:
                    rerouted += 1
                else:
                    held += 1
                new_vehicles.append(v2)
                new_orders += o2
            await deps.repo.save_vehicles(new_vehicles)
            await deps.repo.save_orders(new_orders)
            return TickReport(now.isoformat(), len(index.zones), moved, delivered, rerouted, held)

    async def _reroute(
        self, v: Vehicle, route: RoutePlan, mine: list[DispatchOrder], index: HazardIndex
    ) -> tuple[Vehicle, list[DispatchOrder], bool]:
        deps, now = self.deps, self.deps.clock.now()
        stops = remaining_stops(route, v) or [route.path[-1]]
        decision = await plan_multi_leg(
            v.location,
            stops,
            index=index,
            provider=deps.router,
            limits=deps.limits,
            plan_id=deps.new_id("RT"),
        )
        if decision.status is RouteStatus.OK and decision.route is not None:
            new = decision.route
            orders = [o.model_copy(update={"route": new, "updated_at": now}) for o in mine]
            for o in orders:
                await self._audit(
                    ACTOR, "REROUTED", o, "DISPATCHED", f"hazard crossed route; {decision.reason}"
                )
            return v.model_copy(update={"route_id": new.id, "progress_index": 0}), orders, True
        reason = f"NO_SAFE_ROUTE after new hazard: {decision.reason}"[:300]
        orders = [
            o.model_copy(
                update={"status": OrderStatus.PENDING_HUMAN_APPROVAL, "reason": reason, "updated_at": now}
            )
            for o in mine
        ]
        for o in orders:
            await self._audit(ACTOR, "HELD", o, "PENDING_HUMAN_APPROVAL", reason)
        return v.model_copy(update={"status": VehicleStatus.HELD}), orders, False
