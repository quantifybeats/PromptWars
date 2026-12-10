"""Vehicle assignment as a Capacitated VRP with Time Windows and pickup-delivery (OR-Tools).

Each *load* is picked up at a depot and delivered to the request site before its
deadline. Vehicles start where they are and may end anywhere (dummy end node with
zero arc cost). Loads that cannot be served (no capacity / too far) are dropped via
a disjunction penalty and reported as unassigned — never forced.

Planning distances are haversine x ``road_factor`` (a documented estimate); the real
road geometry for the chosen legs is then produced by the safe-routing rule.
Search is deterministic: PATH_CHEAPEST_ARC + GREEDY_DESCENT (reaches a local optimum
and stops) under a hard time limit.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from ortools.constraint_solver import pywrapcp, routing_enums_pb2

from app.models import LatLng, SupplyItem, Vehicle
from app.tools.allocation import Shipment
from app.tools.geo import haversine_km

_DROP_PENALTY = 10_000_000


class StopKind(StrEnum):
    PICKUP = "PICKUP"
    DELIVERY = "DELIVERY"


@dataclass(frozen=True, slots=True)
class Load:
    id: str
    demand_id: str
    depot_id: str
    pickup: LatLng
    dropoff: LatLng
    items: dict[SupplyItem, int]
    deadline_min: int

    @property
    def units(self) -> int:
        return sum(self.items.values())


@dataclass(frozen=True, slots=True)
class Stop:
    load_id: str
    kind: StopKind
    location: LatLng


@dataclass(frozen=True, slots=True)
class VrpResult:
    routes: dict[str, tuple[Stop, ...]]  # vehicle_id -> ordered stops (only used vehicles)
    unassigned: tuple[str, ...]  # load ids


@dataclass(frozen=True, slots=True)
class VrpParams:
    speed_kmh: float
    road_factor: float
    time_limit_s: float


def build_loads(
    shipments: Sequence[Shipment],
    *,
    depots: dict[str, LatLng],
    destinations: dict[str, LatLng],
    deadlines_min: dict[str, int],
    max_load_units: int,
) -> list[Load]:
    """Group shipments per (demand, depot) and split into loads no larger than ``max_load_units``."""
    grouped: dict[tuple[str, str], dict[SupplyItem, int]] = {}
    for s in shipments:
        bucket = grouped.setdefault((s.demand_id, s.depot_id), {})
        bucket[s.item] = bucket.get(s.item, 0) + s.quantity
    loads: list[Load] = []

    def emit(demand_id: str, depot_id: str, items: dict[SupplyItem, int]) -> None:
        loads.append(
            Load(
                id=f"{demand_id}-L{len(loads)}",
                demand_id=demand_id,
                depot_id=depot_id,
                pickup=depots[depot_id],
                dropoff=destinations[demand_id],
                items=dict(items),
                deadline_min=deadlines_min[demand_id],
            )
        )

    for (demand_id, depot_id), items in sorted(grouped.items()):
        chunk: dict[SupplyItem, int] = {}
        room = max_load_units
        for item in sorted(items):
            left = items[item]
            while left > 0:
                take = min(left, room)
                chunk[item] = chunk.get(item, 0) + take
                left -= take
                room -= take
                if room == 0:
                    emit(demand_id, depot_id, chunk)
                    chunk, room = {}, max_load_units
        if chunk:
            emit(demand_id, depot_id, chunk)
    return loads


def solve_vrp(vehicles: Sequence[Vehicle], loads: Sequence[Load], params: VrpParams) -> VrpResult:
    if not loads:
        return VrpResult({}, ())
    if not vehicles:
        return VrpResult({}, tuple(ld.id for ld in loads))

    # Node layout: 0 = dummy end, 1..V = vehicle starts, then (pickup, delivery) per load.
    points: list[LatLng | None] = [None, *(v.location for v in vehicles)]
    node_info: dict[int, tuple[Load, StopKind]] = {}
    for ld in loads:
        node_info[len(points)] = (ld, StopKind.PICKUP)
        points.append(ld.pickup)
        node_info[len(points)] = (ld, StopKind.DELIVERY)
        points.append(ld.dropoff)

    n_vehicles = len(vehicles)
    manager = pywrapcp.RoutingIndexManager(
        len(points), n_vehicles, list(range(1, n_vehicles + 1)), [0] * n_vehicles
    )
    model = pywrapcp.RoutingModel(manager)

    def km(i: int, j: int) -> float:
        a, b = points[i], points[j]
        return 0.0 if a is None or b is None else haversine_km(a, b) * params.road_factor

    def dist_cb(fi: int, ti: int) -> int:
        return round(km(manager.IndexToNode(fi), manager.IndexToNode(ti)) * 10)

    def time_cb(fi: int, ti: int) -> int:
        return round(km(manager.IndexToNode(fi), manager.IndexToNode(ti)) / params.speed_kmh * 60)

    def demand_cb(fi: int) -> int:
        info = node_info.get(manager.IndexToNode(fi))
        if info is None:
            return 0
        return info[0].units if info[1] is StopKind.PICKUP else -info[0].units

    dist_idx = model.RegisterTransitCallback(dist_cb)
    model.SetArcCostEvaluatorOfAllVehicles(dist_idx)

    horizon = max(ld.deadline_min for ld in loads)
    time_idx = model.RegisterTransitCallback(time_cb)
    model.AddDimension(time_idx, horizon, horizon, True, "Time")
    time_dim = model.GetDimensionOrDie("Time")

    cap_idx = model.RegisterUnaryTransitCallback(demand_cb)
    model.AddDimensionWithVehicleCapacity(cap_idx, 0, [v.capacity_units for v in vehicles], True, "Capacity")

    solver = model.solver()
    for node, (ld, kind) in node_info.items():
        if kind is not StopKind.PICKUP:
            continue
        p, d = manager.NodeToIndex(node), manager.NodeToIndex(node + 1)
        model.AddPickupAndDelivery(p, d)
        solver.Add(model.VehicleVar(p) == model.VehicleVar(d))
        solver.Add(time_dim.CumulVar(p) <= time_dim.CumulVar(d))
        time_dim.CumulVar(d).SetRange(0, ld.deadline_min)
        model.AddDisjunction([p], _DROP_PENALTY)
        model.AddDisjunction([d], _DROP_PENALTY)

    search = pywrapcp.DefaultRoutingSearchParameters()
    search.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    search.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GREEDY_DESCENT
    search.time_limit.FromMilliseconds(round(params.time_limit_s * 1000))

    solution = model.SolveWithParameters(search)
    if solution is None:
        return VrpResult({}, tuple(ld.id for ld in loads))

    routes: dict[str, tuple[Stop, ...]] = {}
    served: set[str] = set()
    for v_idx, vehicle in enumerate(vehicles):
        stops: list[Stop] = []
        index = solution.Value(model.NextVar(model.Start(v_idx)))
        while not model.IsEnd(index):
            ld, kind = node_info[manager.IndexToNode(index)]
            stops.append(Stop(ld.id, kind, ld.pickup if kind is StopKind.PICKUP else ld.dropoff))
            served.add(ld.id)
            index = solution.Value(model.NextVar(index))
        if stops:
            routes[vehicle.id] = tuple(stops)
    return VrpResult(routes, tuple(ld.id for ld in loads if ld.id not in served))
