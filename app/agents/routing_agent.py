"""RoutingAgent: applies the safe-routing rule to every vehicle's planned stop sequence."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from pydantic import SkipValidation

from app.agents.deps import DispatchBoard, SwarmDeps
from app.models import RouteDecision, RouteStatus
from app.tools.routing import plan_multi_leg


class RoutingAgent(BaseAgent):
    deps: SkipValidation[SwarmDeps]
    board: SkipValidation[DispatchBoard]

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        board, deps = self.board, self.deps
        vrp, index = board.vrp, board.index
        if vrp is None or index is None:
            yield Event(author=self.name, output={"routed": 0})
            return
        vehicles = {v.id: v for v in board.vehicles}
        plan_ids = {vid: deps.new_id("RT") for vid in sorted(vrp.routes)}

        async def route(vid: str) -> tuple[str, RouteDecision]:
            stops = [s.location for s in vrp.routes[vid]]
            decision = await plan_multi_leg(
                vehicles[vid].location,
                stops,
                index=index,
                provider=deps.router,
                limits=deps.limits,
                plan_id=plan_ids[vid],
            )
            return vid, decision

        results = await asyncio.gather(*(route(vid) for vid in sorted(vrp.routes)))
        board.routes = dict(results)
        unsafe = sum(1 for _, d in results if d.status is RouteStatus.NO_SAFE_ROUTE)
        yield Event(author=self.name, output={"routed": len(results), "no_safe_route": unsafe})
