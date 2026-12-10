"""Deterministic safe-routing rule (README > Safe routing).

1. Every active (buffered) hazard polygon within the provider's ``avoid_polygons``
   limits (area AND extent) and the trip within the avoid-route limit
   -> ask the provider to route around the hazards, then re-check with shapely.
2. Otherwise -> request alternatives (several only if the trip is short enough,
   else one), discard every candidate that touches a hazard, rank by duration.
3. Nothing safe -> ``NO_SAFE_ROUTE`` with a reason. A route is never invented.

Trip length for the thresholds is the straight-line (haversine) distance, which is
what is known *before* calling the provider.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models import (
    LatLng,
    RouteCandidate,
    RouteDecision,
    RoutePlan,
    RouteStatus,
    RoutingStrategy,
)
from app.services.protocols import RouteProvider, RoutingUnavailableError
from app.tools.geo import haversine_km, line_of
from app.tools.hazards import HazardIndex

_EPS = 1e-6  # tolerance for float round-off when comparing against provider limits


@dataclass(frozen=True, slots=True)
class RoutingLimits:
    avoid_max_area_km2: float
    avoid_max_extent_km: float
    avoid_max_route_km: float
    alternatives_max_route_km: float
    alternatives_count: int


@dataclass(frozen=True, slots=True)
class StrategyChoice:
    strategy: RoutingStrategy
    alternatives: int
    reason: str


def select_strategy(index: HazardIndex, trip_km: float, limits: RoutingLimits) -> StrategyChoice:
    """Pure branch selection for the safe-routing rule (no I/O)."""
    polygons = index.buffered_polygons()
    too_big = [
        p
        for p in polygons
        if index.proj.area_km2(p) > limits.avoid_max_area_km2 + _EPS
        or index.proj.extent_km(p) > limits.avoid_max_extent_km + _EPS
    ]
    if not too_big and trip_km <= limits.avoid_max_route_km:
        return StrategyChoice(RoutingStrategy.AVOID_POLYGONS, 1, "hazards within avoid_polygons limits")
    alternatives = limits.alternatives_count if trip_km <= limits.alternatives_max_route_km else 1
    why = "hazard exceeds avoid_polygons limits" if too_big else "trip exceeds avoid_polygons distance limit"
    return StrategyChoice(RoutingStrategy.ALTERNATIVES, alternatives, why)


def route_is_safe(path: tuple[LatLng, ...] | list[LatLng], index: HazardIndex) -> bool:
    """A route is safe iff it neither enters, touches, nor passes within the buffer of any active hazard."""
    return not index.intersects(line_of(path))


def _to_plan(c: RouteCandidate, plan_id: str, strategy: RoutingStrategy, index: HazardIndex) -> RoutePlan:
    clearance = index.clearance_km(line_of(c.path))
    return RoutePlan(
        id=plan_id,
        path=c.path,
        distance_km=round(c.distance_km, 3),
        duration_min=round(c.duration_min, 2),
        strategy=strategy,
        hazard_clearance_km=None if clearance is None else round(clearance, 3),
    )


def rank_safe(candidates: list[RouteCandidate], index: HazardIndex) -> list[RouteCandidate]:
    """Keep only safe candidates, fastest first (ties broken by distance for determinism)."""
    safe = [c for c in candidates if route_is_safe(c.path, index)]
    return sorted(safe, key=lambda c: (c.duration_min, c.distance_km))


async def plan_safe_route(
    origin: LatLng,
    destination: LatLng,
    *,
    index: HazardIndex,
    provider: RouteProvider,
    limits: RoutingLimits,
    plan_id: str,
) -> RouteDecision:
    trip_km = haversine_km(origin, destination)
    choice = select_strategy(index, trip_km, limits)
    avoid = (
        index.buffered_polygons()
        if choice.strategy is RoutingStrategy.AVOID_POLYGONS and not index.empty
        else None
    )
    try:
        candidates = await provider.directions(
            origin, destination, avoid=avoid, alternatives=choice.alternatives
        )
    except RoutingUnavailableError as exc:
        return RouteDecision(
            status=RouteStatus.NO_SAFE_ROUTE,
            reason=f"routing provider unavailable: {exc}"[:300],
        )

    safe = rank_safe(candidates, index)
    if not safe:
        reason = (
            "avoid_polygons route still crosses a hazard (rejected by safety net)"
            if choice.strategy is RoutingStrategy.AVOID_POLYGONS
            else f"all {len(candidates)} alternative(s) cross a hazard"
        )
        return RouteDecision(
            status=RouteStatus.NO_SAFE_ROUTE,
            reason=reason,
            candidates_considered=len(candidates),
        )
    return RouteDecision(
        status=RouteStatus.OK,
        route=_to_plan(safe[0], plan_id, choice.strategy, index),
        reason=f"{choice.strategy.value}: {choice.reason}; {len(safe)}/{len(candidates)} candidate(s) safe",
        candidates_considered=len(candidates),
    )
