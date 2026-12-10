"""Composition root: builds the dependency graph for simulation or live mode."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from google.adk.models.base_llm import BaseLlm

from app.agents.deps import SwarmDeps
from app.agents.engine import SwarmEngine
from app.config import Settings
from app.services.audit_log import AuditLog
from app.services.clock import ManualClock
from app.services.metrics import Metrics
from app.services.mocks import InMemoryRepository, SimRouteProvider, SimWeatherProvider
from app.services.seed import seed_depots, seed_vehicles

SIM_START = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)


def build_simulation(
    settings: Settings, *, llm: BaseLlm | None = None, start: datetime = SIM_START
) -> tuple[SwarmEngine, SwarmDeps]:
    """Fully offline swarm: seeded weather, synthetic router, in-memory repository."""
    clock = ManualClock(start)
    repo = InMemoryRepository(seed_depots(), seed_vehicles())
    deps = SwarmDeps(
        settings=settings,
        clock=clock,
        rng=random.Random(settings.seed),  # noqa: S311 - determinism, not security
        weather=SimWeatherProvider(clock_now=clock.now, start=start, rng=random.Random(settings.seed + 1)),  # noqa: S311
        router=SimRouteProvider(speed_kmh=settings.vehicle_speed_kmh, road_factor=settings.road_factor),
        repo=repo,
        metrics=Metrics(),
        audit=AuditLog(repo, clock),
        llm=llm,
    )
    advance: Callable[[timedelta], None] = clock.advance
    return SwarmEngine(deps, advance_clock=advance), deps
