"""Deterministic gather agents (ADK ``BaseAgent`` subclasses, no LLM).

They run concurrently inside the dispatch ``Workflow`` fan-out. Each fills its own
section of the request's :class:`DispatchBoard` and yields a small summary as its
node output (visible in the ADK event stream).
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import timedelta

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from pydantic import SkipValidation

from app.agents.deps import DispatchBoard, SwarmDeps
from app.models import HazardZone
from app.services.metrics import Outcome
from app.services.protocols import WeatherUnavailableError
from app.tools.hazards import grid_points, samples_to_hazards


async def get_hazards(deps: SwarmDeps) -> list[HazardZone]:
    """Tool: sample the weather grid over the operating bbox and convert it to hazard polygons."""
    s = deps.settings
    points = grid_points(
        s.region_min_lat, s.region_max_lat, s.region_min_lng, s.region_max_lng, s.weather_grid_step_deg
    )
    now = deps.clock.now()
    try:
        samples = await deps.weather.sample(points)
    except WeatherUnavailableError:
        # Fail safe: an outage must not erase storms we already know about. Keep the last
        # stored hazards that have not expired; they are re-checked on the next refresh.
        deps.metrics.incr("weather", Outcome.FALLBACK)
        *_, stored = await deps.repo.load_state()
        return [h for h in stored if h.is_active(now)]
    return samples_to_hazards(
        samples,
        step_deg=s.weather_grid_step_deg,
        thresholds=deps.thresholds,
        now=now,
        ttl=timedelta(minutes=s.hazard_ttl_minutes),
        id_prefix=f"hz{int(now.timestamp())}",
    )


class _BoardAgent(BaseAgent):
    deps: SkipValidation[SwarmDeps]
    board: SkipValidation[DispatchBoard]


class WeatherHazardAgent(_BoardAgent):
    """Monitors weather: grid -> thresholded cells -> merged hazard polygons with expiry."""

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        hazards = await get_hazards(self.deps)
        await self.deps.repo.save_hazards(hazards)
        self.board.hazards = hazards
        yield Event(author=self.name, output={"hazards": len(hazards)})


class FleetAgent(_BoardAgent):
    """Tracks vehicle positions, capacity and status."""

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        self.board.vehicles = await self.deps.repo.list_vehicles()
        idle = sum(1 for v in self.board.vehicles if v.status == "IDLE")
        yield Event(author=self.name, output={"vehicles": len(self.board.vehicles), "idle": idle})


class InventoryAgent(_BoardAgent):
    """Knows depots and stock levels; reservations go through the repository transaction."""

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        self.board.depots = await self.deps.repo.list_depots()
        units = sum(sum(d.stock.values()) for d in self.board.depots)
        yield Event(author=self.name, output={"depots": len(self.board.depots), "units": units})
