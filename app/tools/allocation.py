"""Supply allocation with OR-Tools min-cost max-flow.

One flow network per supply item (items share no capacity, so they are independent):

    source -> depot_i   capacity = stock_i(item), cost 0
    depot_i -> demand_j capacity = demand_j(item), cost = round(km(depot_i, demand_j) * 10)
    demand_j -> sink    capacity = demand_j(item), cost 0

``solve_max_flow_with_min_cost`` ships as much as stock allows (shortages are what
is left) at the lowest total distance. Solves several demands at once, so a batch
of requests competes fairly for scarce stock.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ortools.graph.python import min_cost_flow

from app.models import Depot, LatLng, SupplyItem
from app.tools.geo import haversine_km

_COST_SCALE = 10  # costs are integers: tenths of a km


@dataclass(frozen=True, slots=True)
class Demand:
    id: str
    location: LatLng
    items: dict[SupplyItem, int]


@dataclass(frozen=True, slots=True)
class Shipment:
    demand_id: str
    depot_id: str
    item: SupplyItem
    quantity: int


@dataclass(frozen=True, slots=True)
class AllocationResult:
    shipments: tuple[Shipment, ...]
    shortages: dict[str, dict[SupplyItem, int]]  # demand_id -> item -> missing units


class AllocationError(RuntimeError):
    pass


def allocate(demands: Sequence[Demand], depots: Sequence[Depot]) -> AllocationResult:
    shipments: list[Shipment] = []
    shortages: dict[str, dict[SupplyItem, int]] = {}
    for item in SupplyItem:
        wanted = [d for d in demands if d.items.get(item, 0) > 0]
        if not wanted:
            continue
        stocked = [dp for dp in depots if dp.stock.get(item, 0) > 0]
        delivered: dict[str, int] = {d.id: 0 for d in wanted}
        if stocked:
            for s in _solve_item(item, wanted, stocked):
                shipments.append(s)
                delivered[s.demand_id] += s.quantity
        for d in wanted:
            missing = d.items[item] - delivered[d.id]
            if missing > 0:
                shortages.setdefault(d.id, {})[item] = missing
    shipments.sort(key=lambda s: (s.demand_id, s.depot_id, s.item.value))
    return AllocationResult(tuple(shipments), shortages)


def _solve_item(item: SupplyItem, wanted: Sequence[Demand], stocked: Sequence[Depot]) -> list[Shipment]:
    smcf = min_cost_flow.SimpleMinCostFlow()
    source, sink = 0, 1
    depot_node = {dp.id: 2 + i for i, dp in enumerate(stocked)}
    demand_node = {d.id: 2 + len(stocked) + j for j, d in enumerate(wanted)}
    total = sum(dp.stock[item] for dp in stocked)

    for dp in stocked:
        smcf.add_arc_with_capacity_and_unit_cost(source, depot_node[dp.id], dp.stock[item], 0)
    transport_arcs: dict[int, tuple[str, str]] = {}
    for dp in stocked:
        for d in wanted:
            cost = round(haversine_km(dp.location, d.location) * _COST_SCALE)
            arc = smcf.add_arc_with_capacity_and_unit_cost(
                depot_node[dp.id], demand_node[d.id], d.items[item], cost
            )
            transport_arcs[arc] = (dp.id, d.id)
    for d in wanted:
        smcf.add_arc_with_capacity_and_unit_cost(demand_node[d.id], sink, d.items[item], 0)
    smcf.set_node_supply(source, total)
    smcf.set_node_supply(sink, -total)

    status = smcf.solve_max_flow_with_min_cost()
    if status != smcf.OPTIMAL:
        raise AllocationError(f"min-cost flow failed for {item.value}: status {status}")
    return [
        Shipment(demand_id=d_id, depot_id=dp_id, item=item, quantity=int(smcf.flow(arc)))
        for arc, (dp_id, d_id) in transport_arcs.items()
        if smcf.flow(arc) > 0
    ]
