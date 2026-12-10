"""Simulation implementations of every Protocol. Zero network, zero keys, fully deterministic."""

from __future__ import annotations

import asyncio
import math
import random
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

import shapely
from shapely import Polygon

from app.models import (
    AuditEvent,
    Depot,
    DispatchOrder,
    HazardZone,
    LatLng,
    RouteCandidate,
    SupplyItem,
    Vehicle,
    WeatherSample,
)
from app.services.protocols import ConflictError, RoutingUnavailableError, StateSnapshot
from app.tools.geo import haversine_km, line_of, path_length_km

DEFAULT_STORM_FROM = LatLng(lat=19.45, lng=86.55)
DEFAULT_STORM_TO = LatLng(lat=20.75, lng=84.9)

# --- Weather -----------------------------------------------------------------------------------


class SimWeatherProvider:
    """A cyclone whose eye moves in a straight line across the region over ``duration``.

    Gusts and rain fall off as a Gaussian of the distance to the eye; a seeded RNG adds
    small, reproducible noise.
    """

    def __init__(
        self,
        *,
        clock_now: Callable[[], datetime],
        start: datetime,
        rng: random.Random,
        path_from: LatLng = DEFAULT_STORM_FROM,
        path_to: LatLng = DEFAULT_STORM_TO,
        duration: timedelta = timedelta(hours=18),
        radius_km: float = 22.0,
        peak_gust_kmh: float = 150.0,
        peak_rain_mm: float = 40.0,
    ) -> None:
        self._now = clock_now
        self._start = start
        self._rng = rng
        self._from, self._to = path_from, path_to
        self._duration = duration
        self._radius = radius_km
        self._peak_gust = peak_gust_kmh
        self._peak_rain = peak_rain_mm

    def eye(self, at: datetime) -> LatLng:
        f = min(1.0, max(0.0, (at - self._start) / self._duration))
        return LatLng(
            lat=self._from.lat + (self._to.lat - self._from.lat) * f,
            lng=self._from.lng + (self._to.lng - self._from.lng) * f,
        )

    async def sample(self, points: Sequence[LatLng]) -> list[WeatherSample]:
        eye = self.eye(self._now())
        out: list[WeatherSample] = []
        for p in points:
            k = math.exp(-((haversine_km(p, eye) / self._radius) ** 2))
            gust = max(0.0, self._peak_gust * k + self._rng.uniform(-3, 3))
            rain = max(0.0, self._peak_rain * k + self._rng.uniform(-0.5, 0.5))
            code = 95 if k > 0.6 else (63 if k > 0.2 else 2)
            out.append(
                WeatherSample(
                    location=p,
                    wind_gusts_kmh=round(gust, 1),
                    precipitation_mm=round(rain, 1),
                    weather_code=code,
                )
            )
        return out


# --- Routing -----------------------------------------------------------------------------------

_OFFSETS = (0.0, 0.3, -0.3, 0.6, -0.6, 1.0, -1.0)


class SimRouteProvider:
    """Emulates a road router: candidate routes are smooth arcs bulging sideways.

    * ``avoid`` given  -> first arc (straightest first) clear of every avoid polygon,
      or the straight arc if none is (like a router that cannot comply; the safety
      net must then reject it).
    * otherwise        -> the ``alternatives`` straightest arcs.
    ``fail_with`` makes it raise, to exercise provider-outage paths.
    """

    def __init__(self, *, speed_kmh: float, road_factor: float, samples: int = 16) -> None:
        self._speed = speed_kmh
        self._road_factor = road_factor
        self._samples = samples
        self.calls = 0
        self.fail_with: str | None = None

    def _arc(self, a: LatLng, b: LatLng, offset: float) -> tuple[LatLng, ...]:
        mx, my = (a.lng + b.lng) / 2, (a.lat + b.lat) / 2
        dx, dy = b.lng - a.lng, b.lat - a.lat
        cx, cy = (
            mx - dy * offset,
            my + dx * offset,
        )  # control point on the perpendicular
        pts: list[LatLng] = []
        for i in range(self._samples + 1):
            t = i / self._samples
            x = (1 - t) ** 2 * a.lng + 2 * (1 - t) * t * cx + t**2 * b.lng
            y = (1 - t) ** 2 * a.lat + 2 * (1 - t) * t * cy + t**2 * b.lat
            pts.append(LatLng(lat=round(y, 6), lng=round(x, 6)))
        return tuple(pts)

    def _candidate(self, path: tuple[LatLng, ...]) -> RouteCandidate:
        km = path_length_km(path) * self._road_factor
        return RouteCandidate(
            path=path,
            distance_km=round(km, 3),
            duration_min=round(km / self._speed * 60, 2),
        )

    async def directions(
        self,
        origin: LatLng,
        destination: LatLng,
        *,
        avoid: Sequence[Polygon] | None,
        alternatives: int,
    ) -> list[RouteCandidate]:
        self.calls += 1
        await asyncio.sleep(0)
        if self.fail_with:
            raise RoutingUnavailableError(self.fail_with)
        arcs = [self._arc(origin, destination, o) for o in _OFFSETS]
        if avoid:
            blocked = shapely.unary_union(list(avoid))
            clear = [p for p in arcs if not line_of(p).intersects(blocked)]
            return [self._candidate(clear[0] if clear else arcs[0])]
        return [self._candidate(p) for p in arcs[: max(1, alternatives)]]


# --- Repository ---------------------------------------------------------------------------------


class InMemoryRepository:
    """Process-local repository with the same semantics as the Firestore adapter."""

    def __init__(self, depots: Sequence[Depot], vehicles: Sequence[Vehicle]) -> None:
        self._depots = {d.id: d for d in depots}
        self._vehicles = {v.id: v for v in vehicles}
        self._orders: dict[str, DispatchOrder] = {}
        self._hazards: list[HazardZone] = []
        self._audit: list[AuditEvent] = []
        self._reservations: dict[str, tuple[str, dict[SupplyItem, int], bool]] = {}
        self._idempotency: dict[str, str] = {}
        self._lock = asyncio.Lock()

    async def load_state(self, orders_limit: int | None = None) -> StateSnapshot:
        orders = sorted(self._orders.values(), key=lambda o: o.created_at, reverse=True)
        return StateSnapshot(
            list(self._depots.values()),
            list(self._vehicles.values()),
            orders[:orders_limit] if orders_limit is not None else orders,
            list(self._hazards),
        )

    async def list_depots(self) -> list[Depot]:
        return list(self._depots.values())

    async def list_vehicles(self) -> list[Vehicle]:
        return list(self._vehicles.values())

    async def reserve_stock(self, order_id: str, depot_id: str, items: dict[SupplyItem, int]) -> bool:
        async with self._lock:
            if order_id in self._reservations:
                return False
            depot = self._depots[depot_id]
            if any(depot.stock.get(i, 0) < q for i, q in items.items()):
                raise ConflictError(f"insufficient stock at {depot_id}")
            stock = {i: depot.stock.get(i, 0) - items.get(i, 0) for i in depot.stock}
            self._depots[depot_id] = depot.model_copy(update={"stock": stock})
            self._reservations[order_id] = (depot_id, dict(items), False)
            return True

    async def release_stock(self, order_id: str) -> None:
        async with self._lock:
            res = self._reservations.get(order_id)
            if res is None or res[2]:
                return
            depot_id, items, _ = res
            depot = self._depots[depot_id]
            stock = {i: depot.stock.get(i, 0) + items.get(i, 0) for i in set(depot.stock) | set(items)}
            self._depots[depot_id] = depot.model_copy(update={"stock": stock})
            self._reservations[order_id] = (depot_id, items, True)

    async def save_orders(self, orders: Sequence[DispatchOrder]) -> None:
        for o in orders:
            self._orders[o.id] = o

    async def get_order(self, order_id: str) -> DispatchOrder | None:
        return self._orders.get(order_id)

    async def save_vehicles(self, vehicles: Sequence[Vehicle]) -> None:
        for v in vehicles:
            self._vehicles[v.id] = v

    async def save_hazards(self, hazards: Sequence[HazardZone]) -> None:
        self._hazards = list(hazards)

    async def append_audit(self, event: AuditEvent) -> None:
        async with self._lock:
            last = self._audit[-1] if self._audit else None
            expected_seq = 0 if last is None else last.seq + 1
            if event.seq != expected_seq or (last is not None and event.prev_hash != last.hash):
                raise ConflictError("audit chain conflict")
            self._audit.append(event)

    async def last_audit(self) -> AuditEvent | None:
        return self._audit[-1] if self._audit else None

    async def list_audit(self, limit: int) -> list[AuditEvent]:
        return self._audit[-limit:]

    async def get_idempotent(self, key: str) -> str | None:
        return self._idempotency.get(key)

    async def put_idempotent(self, key: str, request_id: str) -> None:
        self._idempotency.setdefault(key, request_id)
