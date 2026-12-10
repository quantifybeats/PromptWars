"""DispatchCoordinator: the ADK ``Workflow`` that turns one relief request into orders.

Graph (built per request, so each run has its own typed blackboard)::

    START ─┬─ weather_hazard_agent ─┐
           ├─ fleet_agent ──────────┼─ gather_join ─ plan_allocation ─ routing_agent
           └─ inventory_agent ──────┘                                      │
                                     commit_orders ─ dispatch_coordinator (LLM)

Everything up to ``commit_orders`` is deterministic. ``dispatch_coordinator`` is the
only LLM agent: one budgeted Gemini call that *explains* the already-committed plan.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from google.adk import Workflow
from google.adk.agents import LlmAgent
from google.adk.agents.run_config import RunConfig
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.workflow import START, JoinNode
from google.genai import types
from pydantic import ValidationError

from app.agents.deps import DispatchBoard, SwarmDeps
from app.agents.gather import FleetAgent, InventoryAgent, WeatherHazardAgent
from app.agents.llm import SYSTEM_INSTRUCTION, GuardedLlm, build_prompt, template_rationale
from app.agents.routing_agent import RoutingAgent
from app.models import (
    AgentStep,
    DispatchOrder,
    DispatchResult,
    OrderStatus,
    Rationale,
    ReliefRequest,
    RouteDecision,
    RouteStatus,
    Vehicle,
    VehicleStatus,
)
from app.services.protocols import ConflictError
from app.tools.allocation import Demand, allocate
from app.tools.guardrail import decide
from app.tools.vrp import build_loads, solve_vrp

APP_NAME = "reliefswarm"
ACTOR = "dispatch_coordinator"


def _plan_allocation(deps: SwarmDeps, board: DispatchBoard) -> Any:
    async def plan_allocation(node_input: dict[str, Any]) -> dict[str, int]:
        """Tool: OR-Tools min-cost-flow allocation, then CVRPTW vehicle assignment."""
        req = board.request
        board.index = deps.hazard_index(board.hazards, board.now)
        alloc = allocate([Demand(req.id, req.location, dict(req.items))], board.depots)
        board.allocation = alloc
        board.shortages = alloc.shortages.get(req.id, {})
        idle = [v for v in board.vehicles if v.status is VehicleStatus.IDLE]
        board.loads = build_loads(
            alloc.shipments,
            depots={d.id: d.location for d in board.depots},
            destinations={req.id: req.location},
            deadlines_min={req.id: req.deadline_hours * 60},
            max_load_units=max((v.capacity_units for v in idle), default=1),
        )
        # The solver is CPU-bound (bounded by its time limit): keep the event loop free.
        board.vrp = await asyncio.to_thread(solve_vrp, idle, board.loads, deps.vrp_params)
        return {"loads": len(board.loads), "unassigned": len(board.vrp.unassigned)}

    return plan_allocation


def _commit_orders(deps: SwarmDeps, board: DispatchBoard) -> Any:
    async def commit_orders(node_input: Any) -> str:
        """Tool: guardrail decision per vehicle trip, stock reservation, persistence, audit."""
        async with deps.state_lock:
            # Re-read the fleet under the lock: a concurrent dispatch may have taken a truck
            # since this request's gather step.
            busy = {v.id for v in await deps.repo.list_vehicles() if v.status is not VehicleStatus.IDLE}
            orders = [_taken(o) if o.vehicle_id in busy else o for o in build_orders(deps, board)]
            orders = [await _reserve(deps, o) for o in orders]
            await deps.repo.save_orders(orders)
            await deps.repo.save_vehicles(_dispatched_vehicles(board, orders))
        for o in orders:
            await deps.audit.record(
                actor=ACTOR,
                action="ORDER_CREATED",
                entity_id=o.id,
                inputs={"request": board.request.id, "items": o.items, "vehicle": o.vehicle_id},
                outcome=o.status.value,
                reason=o.reason,
            )
        board.orders = orders
        return build_prompt(board)

    return commit_orders


def build_orders(deps: SwarmDeps, board: DispatchBoard) -> list[DispatchOrder]:
    """One order per load. The unit threshold applies to the whole request's allocated units,
    so splitting a big request across several trucks cannot bypass human approval."""
    req, vrp = board.request, board.vrp
    if vrp is None:
        return []
    vehicle_of = {stop.load_id: vid for vid, stops in vrp.routes.items() for stop in stops}
    request_units = sum(ld.units for ld in board.loads)
    orders: list[DispatchOrder] = []
    for ld in board.loads:
        vid = vehicle_of.get(ld.id)
        decision: RouteDecision | None = board.routes.get(vid) if vid else None
        status, reason = decide(units=request_units, vehicle_id=vid, route=decision, policy=deps.policy)
        orders.append(
            DispatchOrder(
                id=deps.new_id("ORD"),
                request_id=req.id,
                depot_id=ld.depot_id,
                vehicle_id=vid,
                items=dict(ld.items),
                status=status,
                reason=reason,
                route=decision.route if decision and decision.status is RouteStatus.OK else None,
                destination=req.location,
                created_at=board.now,
                updated_at=board.now,
            )
        )
    return orders


def _taken(order: DispatchOrder) -> DispatchOrder:
    return order.model_copy(
        update={
            "status": OrderStatus.PENDING_HUMAN_APPROVAL,
            "reason": "assigned truck was taken by a concurrent dispatch; re-plan or approve",
            "route": None,
        }
    )


async def _reserve(deps: SwarmDeps, order: DispatchOrder) -> DispatchOrder:
    try:
        await deps.repo.reserve_stock(order.id, order.depot_id, dict(order.items))
    except ConflictError:
        return order.model_copy(
            update={"status": OrderStatus.PENDING_HUMAN_APPROVAL, "reason": "stock changed during planning"}
        )
    return order


def _dispatched_vehicles(board: DispatchBoard, orders: list[DispatchOrder]) -> list[Vehicle]:
    by_id = {v.id: v for v in board.vehicles}
    out: dict[str, Vehicle] = {}
    for o in orders:
        if o.status is OrderStatus.DISPATCHED and o.vehicle_id and o.route:
            out[o.vehicle_id] = by_id[o.vehicle_id].model_copy(
                update={"status": VehicleStatus.EN_ROUTE, "route_id": o.route.id, "progress_index": 0}
            )
    return list(out.values())


def build_workflow(deps: SwarmDeps, board: DispatchBoard, model: GuardedLlm) -> Workflow:
    gather = (
        WeatherHazardAgent(name="weather_hazard_agent", deps=deps, board=board),
        FleetAgent(name="fleet_agent", deps=deps, board=board),
        InventoryAgent(name="inventory_agent", deps=deps, board=board),
    )
    coordinator = LlmAgent(
        name="dispatch_coordinator",
        model=model,
        instruction=SYSTEM_INSTRUCTION,
        tools=[],  # allowlist is empty: the LLM cannot call or change anything
        output_schema=Rationale,
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
        generate_content_config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=400),
    )
    return Workflow(
        name="dispatch_workflow",
        edges=[
            (
                START,
                gather,
                JoinNode(name="gather_join"),
                _plan_allocation(deps, board),
                RoutingAgent(name="routing_agent", deps=deps, board=board),
                _commit_orders(deps, board),
                coordinator,
            )
        ],
    )


async def run_dispatch(deps: SwarmDeps, request: ReliefRequest) -> DispatchResult:
    """Run the swarm for one request. Dispatch never depends on Gemini succeeding."""
    s = deps.settings
    board = DispatchBoard(request=request, now=deps.clock.now())
    model = GuardedLlm(
        model=s.gemini_model,
        # Over the global budget -> template rationale; dispatch itself is never throttled by it.
        inner=deps.llm
        if deps.llm is not None and deps.llm_budget and deps.llm_budget.try_acquire()
        else None,
        max_calls=s.max_llm_calls_per_request,
        timeout_s=s.llm_timeout_seconds,
        max_retries=s.llm_max_retries,
        metrics=deps.metrics,
        rng=deps.rng,
        fallback=lambda: template_rationale(board),
    )
    sessions = InMemorySessionService()
    runner = Runner(app_name=APP_NAME, node=build_workflow(deps, board, model), session_service=sessions)
    session = await sessions.create_session(app_name=APP_NAME, user_id=ACTOR)
    trigger = types.Content(role="user", parts=[types.Part(text=f"Dispatch relief request {request.id}")])

    reply = ""
    trace: list[AgentStep] = []
    async for event in runner.run_async(
        user_id=ACTOR,
        session_id=session.id,
        new_message=trigger,
        run_config=RunConfig(max_llm_calls=s.max_llm_calls_per_request),
    ):
        output = getattr(event, "output", None)
        if output is not None and event.author:
            text = output if isinstance(output, str) else json.dumps(output, default=str, sort_keys=True)
            node = event.node_info.path if event.node_info and event.node_info.path else event.author
            step = str(node).rsplit("/", 1)[-1].split("@", 1)[0]  # "a/b/plan_allocation@1" -> name
            trace.append(AgentStep(author=step[:64], output=text[:200]))
        if event.author == "dispatch_coordinator" and event.content and event.content.parts:
            reply = "".join(p.text or "" for p in event.content.parts)
    try:
        rationale, source = Rationale.model_validate_json(reply).summary, model.source
    except ValidationError:
        rationale, source = template_rationale(board), "template"
    await deps.audit.record(
        actor=ACTOR,
        action="RATIONALE",
        entity_id=request.id,
        inputs={"orders": [o.id for o in board.orders]},
        outcome=source,
        reason=rationale[:300],
    )
    return DispatchResult(
        request=request,
        orders=tuple(board.orders),
        shortages=board.shortages,
        rationale=rationale,
        rationale_source=source,
        llm_calls=model.calls,
        agent_trace=tuple(trace),
    )
