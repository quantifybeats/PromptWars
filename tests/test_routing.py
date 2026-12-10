"""Safe-routing rule: safety predicate, branch selection, provider handling, escalation."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta

import pytest
from shapely import Polygon

from app.models import LatLng, RouteCandidate, RouteStatus, RoutingStrategy
from app.services.mocks import SimRouteProvider
from app.services.protocols import RoutingUnavailableError
from app.tools.hazards import HazardIndex
from app.tools.routing import RoutingLimits, plan_safe_route, rank_safe, route_is_safe, select_strategy
from tests.conftest import ORIGIN, PROJ, T0, offset, rect_hazard, square_hazard


def index(*hazards, buffer_km: float = 0.0, now=T0) -> HazardIndex:  # type: ignore[no-untyped-def]
    return HazardIndex(hazards, now=now, buffer_km=buffer_km, proj=PROJ)


def straight(a: LatLng, b: LatLng) -> tuple[LatLng, ...]:
    return (a, b)


# --- route_is_safe -------------------------------------------------------------------------

HZ = rect_hazard(ORIGIN, 10, 10)  # spans -5..+5 km around ORIGIN


def test_route_through_hazard_is_unsafe() -> None:
    assert not route_is_safe(straight(offset(ORIGIN, -20), offset(ORIGIN, 20)), index(HZ))


def test_route_touching_hazard_edge_is_unsafe() -> None:
    edge = 5.0
    path = straight(offset(ORIGIN, -20, edge), offset(ORIGIN, 20, edge))
    assert not route_is_safe(path, index(HZ))


def test_route_clear_of_hazard_is_safe() -> None:
    path = straight(offset(ORIGIN, -20, 8), offset(ORIGIN, 20, 8))
    assert route_is_safe(path, index(HZ))


def test_route_inside_buffer_is_unsafe() -> None:
    path = straight(offset(ORIGIN, -20, 6.5), offset(ORIGIN, 20, 6.5))  # 1.5 km from edge
    assert route_is_safe(path, index(HZ, buffer_km=0.0))
    assert not route_is_safe(path, index(HZ, buffer_km=2.0))


def test_expired_hazard_is_ignored() -> None:
    path = straight(offset(ORIGIN, -20), offset(ORIGIN, 20))
    later = T0 + timedelta(hours=2)
    assert route_is_safe(path, index(HZ, now=later))


def test_future_hazard_is_ignored_until_it_starts() -> None:
    future = rect_hazard(ORIGIN, 10, 10, starts=T0 + timedelta(minutes=30))
    path = straight(offset(ORIGIN, -20), offset(ORIGIN, 20))
    assert route_is_safe(path, index(future))
    assert not route_is_safe(path, index(future, now=T0 + timedelta(minutes=31)))


def test_no_hazards_means_every_route_is_safe() -> None:
    assert route_is_safe(straight(ORIGIN, offset(ORIGIN, 5)), index())


# --- select_strategy branch boundaries --------------------------------------------------------


@pytest.mark.parametrize(
    ("area", "expected"),
    [(200.0, RoutingStrategy.AVOID_POLYGONS), (200.5, RoutingStrategy.ALTERNATIVES)],
)
def test_area_boundary(limits: RoutingLimits, area: float, expected: RoutingStrategy) -> None:
    assert select_strategy(index(square_hazard(ORIGIN, area)), 50, limits).strategy is expected


@pytest.mark.parametrize(
    ("extent", "expected"),
    [(20.0, RoutingStrategy.AVOID_POLYGONS), (20.5, RoutingStrategy.ALTERNATIVES)],
)
def test_extent_boundary(limits: RoutingLimits, extent: float, expected: RoutingStrategy) -> None:
    thin = rect_hazard(ORIGIN, extent, 1.0)  # area ~20 km², only the extent matters
    assert select_strategy(index(thin), 50, limits).strategy is expected


def test_one_big_hazard_forces_alternatives_even_if_others_small(limits: RoutingLimits) -> None:
    small = square_hazard(offset(ORIGIN, 40), 10, hid="small")
    big = square_hazard(offset(ORIGIN, -40), 400, hid="big")
    assert select_strategy(index(small, big), 50, limits).strategy is RoutingStrategy.ALTERNATIVES


def test_buffer_counts_towards_avoid_limits(limits: RoutingLimits) -> None:
    hz = square_hazard(ORIGIN, 150)  # 12.2 km side; +2 km buffer each way -> > 200 km²
    assert select_strategy(index(hz), 50, limits).strategy is RoutingStrategy.AVOID_POLYGONS
    assert select_strategy(index(hz, buffer_km=2.0), 50, limits).strategy is RoutingStrategy.ALTERNATIVES


@pytest.mark.parametrize(
    ("trip", "strategy"),
    [(150.0, RoutingStrategy.AVOID_POLYGONS), (151.0, RoutingStrategy.ALTERNATIVES)],
)
def test_trip_boundary_for_avoid_polygons(
    limits: RoutingLimits, trip: float, strategy: RoutingStrategy
) -> None:
    assert select_strategy(index(square_hazard(ORIGIN, 50)), trip, limits).strategy is strategy


@pytest.mark.parametrize(("trip", "alternatives"), [(100.0, 3), (101.0, 1), (151.0, 1)])
def test_trip_boundary_for_alternative_count(limits: RoutingLimits, trip: float, alternatives: int) -> None:
    big = square_hazard(ORIGIN, 1000)
    choice = select_strategy(index(big), trip, limits)
    assert choice.strategy is RoutingStrategy.ALTERNATIVES
    assert choice.alternatives == alternatives


def test_no_hazards_short_trip_uses_avoid_branch(limits: RoutingLimits) -> None:
    assert select_strategy(index(), 20, limits).strategy is RoutingStrategy.AVOID_POLYGONS


# --- plan_safe_route with scripted providers ----------------------------------------------------


class ScriptedProvider:
    def __init__(self, candidates: list[RouteCandidate] | None = None, error: str | None = None) -> None:
        self.candidates = candidates or []
        self.error = error
        self.calls: list[tuple[bool, int]] = []

    async def directions(
        self, origin: LatLng, destination: LatLng, *, avoid: Sequence[Polygon] | None, alternatives: int
    ) -> list[RouteCandidate]:
        self.calls.append((avoid is not None, alternatives))
        if self.error:
            raise RoutingUnavailableError(self.error)
        return self.candidates


def cand(path: tuple[LatLng, ...], minutes: float, km: float = 10.0) -> RouteCandidate:
    return RouteCandidate(path=path, distance_km=km, duration_min=minutes)


A, B = offset(ORIGIN, -20), offset(ORIGIN, 20)
THROUGH = (A, B)
NORTH = (A, offset(ORIGIN, -20, 12), offset(ORIGIN, 20, 12), B)
SOUTH = (A, offset(ORIGIN, -20, -10), offset(ORIGIN, 20, -10), B)


async def test_avoid_polygons_result_that_still_intersects_is_rejected(limits: RoutingLimits) -> None:
    provider = ScriptedProvider([cand(THROUGH, 30)])
    decision = await plan_safe_route(A, B, index=index(HZ), provider=provider, limits=limits, plan_id="r1")
    assert provider.calls == [(True, 1)]
    assert decision.status is RouteStatus.NO_SAFE_ROUTE
    assert decision.route is None
    assert "safety net" in decision.reason


async def test_zero_safe_alternatives_gives_no_safe_route(limits: RoutingLimits) -> None:
    big = square_hazard(ORIGIN, 2500)  # 50 km square: every candidate crosses it
    provider = ScriptedProvider([cand(THROUGH, 30), cand(NORTH, 40), cand(SOUTH, 35)])
    decision = await plan_safe_route(A, B, index=index(big), provider=provider, limits=limits, plan_id="r1")
    assert provider.calls == [(False, 3)]
    assert decision.status is RouteStatus.NO_SAFE_ROUTE
    assert decision.candidates_considered == 3


async def test_alternatives_ranked_by_duration_and_unsafe_dropped(limits: RoutingLimits) -> None:
    long_hz = rect_hazard(ORIGIN, 30, 10)  # 30 km wide -> alternatives branch
    provider = ScriptedProvider([cand(THROUGH, 10), cand(NORTH, 45), cand(SOUTH, 40)])
    decision = await plan_safe_route(
        A, B, index=index(long_hz), provider=provider, limits=limits, plan_id="r1"
    )
    assert decision.status is RouteStatus.OK
    assert decision.route is not None
    assert decision.route.path == SOUTH  # fastest *safe* candidate
    assert decision.route.strategy is RoutingStrategy.ALTERNATIVES
    assert decision.route.hazard_clearance_km is not None
    assert decision.route.hazard_clearance_km > 0


async def test_provider_outage_escalates_instead_of_crashing(limits: RoutingLimits) -> None:
    provider = ScriptedProvider(error="429 quota")
    decision = await plan_safe_route(A, B, index=index(HZ), provider=provider, limits=limits, plan_id="r1")
    assert decision.status is RouteStatus.NO_SAFE_ROUTE
    assert "unavailable" in decision.reason


async def test_sim_provider_detours_around_avoid_polygons(limits: RoutingLimits) -> None:
    provider = SimRouteProvider(speed_kmh=40, road_factor=1.3)
    decision = await plan_safe_route(A, B, index=index(HZ), provider=provider, limits=limits, plan_id="r1")
    assert decision.status is RouteStatus.OK
    assert decision.route is not None
    assert decision.route.strategy is RoutingStrategy.AVOID_POLYGONS
    assert route_is_safe(decision.route.path, index(HZ))


def test_rank_safe_breaks_ties_by_distance() -> None:
    far = cand(NORTH, 30, km=50)
    near = cand(SOUTH, 30, km=40)
    assert rank_safe([far, near], index()) == [near, far]
