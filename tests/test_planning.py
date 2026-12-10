"""Allocation (min-cost flow), VRP (CVRPTW) and the autonomy guardrail."""

from __future__ import annotations

import pytest

from app.models import (
    Depot,
    LatLng,
    OrderStatus,
    RouteDecision,
    RoutePlan,
    RouteStatus,
    RoutingStrategy,
    SupplyItem,
    Vehicle,
)
from app.tools.allocation import Demand, allocate
from app.tools.guardrail import GuardrailPolicy, decide
from app.tools.vrp import StopKind, VrpParams, build_loads, solve_vrp
from tests.conftest import ORIGIN, offset

W, F, M = SupplyItem.WATER, SupplyItem.FOOD, SupplyItem.MEDICAL
NEAR = Depot(id="near", name="Near", location=offset(ORIGIN, 10), stock={W: 100, F: 50})
FAR = Depot(id="far", name="Far", location=offset(ORIGIN, 60), stock={W: 100, F: 0})
SITE = Demand(id="req1", location=ORIGIN, items={W: 100})


# --- allocation ---------------------------------------------------------------------------------


def test_exact_fit_uses_nearest_depot_only() -> None:
    res = allocate([SITE], [NEAR, FAR])
    assert [(s.depot_id, s.quantity) for s in res.shipments] == [("near", 100)]
    assert res.shortages == {}


def test_multi_depot_split_when_nearest_runs_short() -> None:
    res = allocate([Demand(id="req1", location=ORIGIN, items={W: 150})], [NEAR, FAR])
    assert {(s.depot_id, s.quantity) for s in res.shipments} == {("near", 100), ("far", 50)}
    assert res.shortages == {}


def test_shortage_reported_when_total_stock_insufficient() -> None:
    res = allocate([Demand(id="req1", location=ORIGIN, items={W: 260, F: 60})], [NEAR, FAR])
    assert sum(s.quantity for s in res.shipments if s.item is W) == 200
    assert res.shortages == {"req1": {W: 60, F: 10}}


def test_zero_stock_everywhere_is_full_shortage() -> None:
    res = allocate([Demand(id="req1", location=ORIGIN, items={M: 5})], [NEAR, FAR])
    assert res.shipments == ()
    assert res.shortages == {"req1": {M: 5}}


def test_batch_of_demands_minimises_total_distance() -> None:
    far_site = Demand(id="b", location=offset(ORIGIN, 70), items={W: 100})
    near_site = Demand(id="a", location=offset(ORIGIN, 5), items={W: 100})
    res = allocate([near_site, far_site], [NEAR, FAR])
    assert {(s.demand_id, s.depot_id) for s in res.shipments} == {("a", "near"), ("b", "far")}


# --- VRP -------------------------------------------------------------------------------------------

PARAMS = VrpParams(speed_kmh=40, road_factor=1.3, time_limit_s=1.0)


def _loads(units: int, cap: int, deadline: int = 600):  # type: ignore[no-untyped-def]
    res = allocate([Demand(id="req1", location=ORIGIN, items={W: units})], [NEAR, FAR])
    return build_loads(
        res.shipments,
        depots={"near": NEAR.location, "far": FAR.location},
        destinations={"req1": ORIGIN},
        deadlines_min={"req1": deadline},
        max_load_units=cap,
    )


def test_build_loads_splits_by_capacity() -> None:
    loads = _loads(100, cap=40)
    assert [ld.units for ld in loads] == [40, 40, 20]
    assert len({ld.id for ld in loads}) == 3


def test_vrp_assigns_nearest_vehicle_with_pickup_before_delivery() -> None:
    near_truck = Vehicle(id="v-near", name="n", location=offset(ORIGIN, 12), capacity_units=200)
    far_truck = Vehicle(id="v-far", name="f", location=offset(ORIGIN, 90), capacity_units=200)
    res = solve_vrp([far_truck, near_truck], _loads(100, cap=200), PARAMS)
    assert res.unassigned == ()
    assert list(res.routes) == ["v-near"]
    assert [s.kind for s in res.routes["v-near"]] == [StopKind.PICKUP, StopKind.DELIVERY]


def test_vrp_respects_capacity() -> None:
    small = Vehicle(id="v1", name="s", location=NEAR.location, capacity_units=50)
    res = solve_vrp([small], _loads(100, cap=100), PARAMS)
    assert res.unassigned == ("req1-L0",)


def test_vrp_drops_loads_that_miss_the_deadline() -> None:
    truck = Vehicle(id="v1", name="t", location=offset(ORIGIN, 400), capacity_units=500)
    res = solve_vrp([truck], _loads(100, cap=500, deadline=30), PARAMS)
    assert res.routes == {}
    assert res.unassigned == ("req1-L0",)


def test_vrp_with_no_vehicles_or_no_loads() -> None:
    assert solve_vrp([], _loads(10, cap=50), PARAMS).unassigned == ("req1-L0",)
    truck = Vehicle(id="v1", name="t", location=ORIGIN, capacity_units=5)
    assert solve_vrp([truck], [], PARAMS).routes == {}


def test_vrp_is_deterministic() -> None:
    trucks = [
        Vehicle(id=f"v{i}", name="t", location=offset(ORIGIN, i * 7), capacity_units=60) for i in range(4)
    ]
    loads = _loads(180, cap=60)
    assert solve_vrp(trucks, loads, PARAMS) == solve_vrp(trucks, loads, PARAMS)


# --- guardrail ---------------------------------------------------------------------------------------

POLICY = GuardrailPolicy(auto_approve_max_units=500, hazard_buffer_km=2.0)


def ok_route(clearance: float | None = 10.0) -> RouteDecision:
    plan = RoutePlan(
        id="r",
        path=(ORIGIN, LatLng(lat=20.1, lng=85.6)),
        distance_km=12,
        duration_min=20,
        strategy=RoutingStrategy.AVOID_POLYGONS,
        hazard_clearance_km=clearance,
    )
    return RouteDecision(status=RouteStatus.OK, route=plan, reason="ok")


@pytest.mark.parametrize(
    ("units", "status"),
    [
        (499, OrderStatus.DISPATCHED),
        (500, OrderStatus.DISPATCHED),
        (501, OrderStatus.PENDING_HUMAN_APPROVAL),
    ],
)
def test_unit_threshold(units: int, status: OrderStatus) -> None:
    assert decide(units=units, vehicle_id="v", route=ok_route(), policy=POLICY)[0] is status


@pytest.mark.parametrize(
    ("clearance", "status"),
    [
        (1.99, OrderStatus.PENDING_HUMAN_APPROVAL),
        (2.0, OrderStatus.PENDING_HUMAN_APPROVAL),
        (2.01, OrderStatus.DISPATCHED),
        (None, OrderStatus.DISPATCHED),
    ],
)
def test_hazard_clearance_threshold(clearance: float | None, status: OrderStatus) -> None:
    assert decide(units=10, vehicle_id="v", route=ok_route(clearance), policy=POLICY)[0] is status


def test_no_safe_route_always_escalates() -> None:
    bad = RouteDecision(status=RouteStatus.NO_SAFE_ROUTE, reason="all alternatives cross a hazard")
    status, reason = decide(units=1, vehicle_id="v", route=bad, policy=POLICY)
    assert status is OrderStatus.PENDING_HUMAN_APPROVAL
    assert reason.startswith("NO_SAFE_ROUTE")


def test_no_vehicle_or_no_route_escalates() -> None:
    assert (
        decide(units=1, vehicle_id=None, route=ok_route(), policy=POLICY)[0]
        is OrderStatus.PENDING_HUMAN_APPROVAL
    )
    assert decide(units=1, vehicle_id="v", route=None, policy=POLICY)[0] is OrderStatus.PENDING_HUMAN_APPROVAL
