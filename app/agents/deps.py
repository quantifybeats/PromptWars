"""Dependency container and the per-request blackboard shared by the swarm's agents."""

from __future__ import annotations

import asyncio
import random
import secrets
from dataclasses import dataclass, field
from datetime import datetime

from google.adk.models.base_llm import BaseLlm

from app.config import Settings
from app.models import (
    Depot,
    DispatchOrder,
    HazardZone,
    LatLng,
    ReliefRequest,
    RouteDecision,
    SupplyItem,
    Vehicle,
)
from app.services.audit_log import AuditLog
from app.services.metrics import Metrics
from app.services.protocols import Clock, Repository, RouteProvider, WeatherProvider
from app.services.ratelimit import TokenBucket
from app.tools.allocation import AllocationResult
from app.tools.geo import LocalProjection
from app.tools.guardrail import GuardrailPolicy
from app.tools.hazards import HazardIndex, HazardThresholds
from app.tools.routing import RoutingLimits
from app.tools.vrp import Load, VrpParams, VrpResult


@dataclass(frozen=True)
class SwarmDeps:
    """Everything the agents need, injected once at startup (mocks in simulation, adapters live)."""

    settings: Settings
    clock: Clock
    rng: random.Random
    weather: WeatherProvider
    router: RouteProvider
    repo: Repository
    metrics: Metrics
    audit: AuditLog
    llm: BaseLlm | None  # None -> template rationale (simulation / no key)
    state_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    llm_budget: TokenBucket | None = None
    """Process-wide Gemini budget (``LLM_REQUESTS_PER_MINUTE``); created from settings if omitted."""

    def __post_init__(self) -> None:
        if self.llm_budget is None:
            per_min = self.settings.llm_requests_per_minute
            bucket = TokenBucket(rate_per_sec=per_min / 60, capacity=per_min)
            object.__setattr__(self, "llm_budget", bucket)  # frozen dataclass: set once at build

    """Serialises stock/vehicle/order commits in this process (planning and the LLM run outside it)."""

    @property
    def proj(self) -> LocalProjection:
        s = self.settings
        return LocalProjection(
            LatLng(
                lat=(s.region_min_lat + s.region_max_lat) / 2, lng=(s.region_min_lng + s.region_max_lng) / 2
            )
        )

    @property
    def thresholds(self) -> HazardThresholds:
        s = self.settings
        return HazardThresholds(
            s.hazard_wind_gust_kmh, s.hazard_precipitation_mm, frozenset(s.hazard_weather_codes)
        )

    @property
    def limits(self) -> RoutingLimits:
        s = self.settings
        return RoutingLimits(
            avoid_max_area_km2=s.ors_avoid_max_area_km2,
            avoid_max_extent_km=s.ors_avoid_max_extent_km,
            avoid_max_route_km=s.ors_avoid_max_route_km,
            alternatives_max_route_km=s.ors_alternatives_max_route_km,
            alternatives_count=s.ors_alternatives_count,
        )

    @property
    def policy(self) -> GuardrailPolicy:
        return GuardrailPolicy(self.settings.auto_approve_max_units, self.settings.hazard_buffer_km)

    @property
    def vrp_params(self) -> VrpParams:
        s = self.settings
        return VrpParams(s.vehicle_speed_kmh, s.road_factor, s.solver_time_limit_seconds)

    def new_id(self, prefix: str) -> str:
        """Seeded (reproducible) IDs in simulation; CSPRNG IDs live, so restarts and
        instances never collide."""
        if self.settings.simulation_mode:
            return f"{prefix}-{self.rng.getrandbits(48):012x}"
        return f"{prefix}-{secrets.token_hex(8)}"

    def hazard_index(self, hazards: list[HazardZone], now: datetime) -> HazardIndex:
        return HazardIndex(hazards, now=now, buffer_km=self.settings.hazard_buffer_km, proj=self.proj)


@dataclass
class DispatchBoard:
    """Per-request blackboard. Each agent writes only its own section."""

    request: ReliefRequest
    now: datetime
    # gather
    hazards: list[HazardZone] = field(default_factory=list)
    vehicles: list[Vehicle] = field(default_factory=list)
    depots: list[Depot] = field(default_factory=list)
    # plan
    index: HazardIndex | None = None
    allocation: AllocationResult | None = None
    loads: list[Load] = field(default_factory=list)
    vrp: VrpResult | None = None
    # routing
    routes: dict[str, RouteDecision] = field(default_factory=dict)  # vehicle_id -> decision
    # orders
    orders: list[DispatchOrder] = field(default_factory=list)
    shortages: dict[SupplyItem, int] = field(default_factory=dict)
