"""Interfaces for every external dependency. Each has a simulation mock and a live adapter."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple, Protocol, runtime_checkable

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


class Clock(Protocol):
    def now(self) -> datetime:
        """Current timezone-aware UTC time."""
        ...


class WeatherProvider(Protocol):
    async def sample(self, points: Sequence[LatLng]) -> list[WeatherSample]:
        """Current conditions at each point (same order as ``points``)."""
        ...


class RouteProvider(Protocol):
    async def directions(
        self,
        origin: LatLng,
        destination: LatLng,
        *,
        avoid: Sequence[Polygon] | None,
        alternatives: int,
    ) -> list[RouteCandidate]:
        """Up to ``alternatives`` candidate routes; raise ``RoutingUnavailableError`` on failure."""
        ...


class StateSnapshot(NamedTuple):
    """One batched read of the operational state (named fields; still unpacks like a tuple)."""

    depots: list[Depot]
    vehicles: list[Vehicle]
    orders: list[DispatchOrder]
    hazards: list[HazardZone]


class WeatherUnavailableError(RuntimeError):
    """The weather provider could not answer (network, quota, malformed payload)."""


class RoutingUnavailableError(RuntimeError):
    """The routing provider could not answer (quota, 5xx, timeout, no route)."""


class ConflictError(RuntimeError):
    """A write lost a race or violated an invariant (insufficient stock, audit chain head moved)."""


@runtime_checkable
class Repository(Protocol):
    async def load_state(self, orders_limit: int | None = None) -> StateSnapshot:
        """Concurrent read of everything the UI and planner need. ``orders_limit`` keeps only the
        newest N orders (the dashboard); planners pass ``None`` because they need every order."""
        ...

    async def list_depots(self) -> list[Depot]: ...

    async def list_vehicles(self) -> list[Vehicle]: ...

    async def reserve_stock(self, order_id: str, depot_id: str, items: dict[SupplyItem, int]) -> bool:
        """Atomically decrement stock. Idempotent by ``order_id``: returns False if already reserved."""
        ...

    async def release_stock(self, order_id: str) -> None:
        """Return a reservation's stock (on rejection). No-op if unknown/already released."""
        ...

    async def save_orders(self, orders: Sequence[DispatchOrder]) -> None: ...

    async def get_order(self, order_id: str) -> DispatchOrder | None: ...

    async def save_vehicles(self, vehicles: Sequence[Vehicle]) -> None: ...

    async def save_hazards(self, hazards: Sequence[HazardZone]) -> None:
        """Replace the current hazard set."""
        ...

    async def append_audit(self, event: AuditEvent) -> None:
        """Append-only; raise if ``event.seq`` or ``prev_hash`` does not extend the chain."""
        ...

    async def last_audit(self) -> AuditEvent | None: ...

    async def list_audit(self, limit: int) -> list[AuditEvent]: ...

    async def get_idempotent(self, key: str) -> str | None:
        """Request id previously stored for an ``Idempotency-Key``."""
        ...

    async def put_idempotent(self, key: str, request_id: str) -> None: ...
