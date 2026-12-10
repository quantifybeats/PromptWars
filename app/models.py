"""Domain model. Every boundary (API, repository, external adapters) validates through these.

Models are strict, frozen and reject unknown fields. State changes use
``model.model_copy(update=...)`` so no object is mutated in place.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

MAX_UNITS_PER_ITEM = 10_000
MAX_NOTES_CHARS = 500

Lat = Annotated[float, Field(ge=-90.0, le=90.0)]
Lng = Annotated[float, Field(ge=-180.0, le=180.0)]
Quantity = Annotated[int, Field(gt=0, le=MAX_UNITS_PER_ITEM)]
Stock = Annotated[int, Field(ge=0, le=1_000_000)]
Identifier = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")]
Name = Annotated[str, Field(min_length=1, max_length=80)]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


# --- Enums ------------------------------------------------------------------------------


class SupplyItem(StrEnum):
    WATER = "WATER"
    FOOD = "FOOD"
    MEDICAL = "MEDICAL"
    SHELTER = "SHELTER"


class Priority(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class VehicleStatus(StrEnum):
    IDLE = "IDLE"
    EN_ROUTE = "EN_ROUTE"
    HELD = "HELD"


class OrderStatus(StrEnum):
    DISPATCHED = "DISPATCHED"
    PENDING_HUMAN_APPROVAL = "PENDING_HUMAN_APPROVAL"
    REJECTED = "REJECTED"
    DELIVERED = "DELIVERED"


class Severity(StrEnum):
    MODERATE = "MODERATE"
    SEVERE = "SEVERE"
    EXTREME = "EXTREME"


class RouteStatus(StrEnum):
    OK = "OK"
    NO_SAFE_ROUTE = "NO_SAFE_ROUTE"


class RoutingStrategy(StrEnum):
    AVOID_POLYGONS = "AVOID_POLYGONS"
    ALTERNATIVES = "ALTERNATIVES"


# --- Value objects --------------------------------------------------------------------------


class LatLng(_Frozen):
    lat: Lat
    lng: Lng


class WeatherSample(_Frozen):
    """One grid-point reading parsed from the weather provider."""

    location: LatLng
    wind_gusts_kmh: Annotated[float, Field(ge=0, le=500)]
    precipitation_mm: Annotated[float, Field(ge=0, le=1000)]
    weather_code: Annotated[int, Field(ge=0, le=99)]


# --- Entities -------------------------------------------------------------------------------


class ReliefRequestIn(_Frozen):
    """Public request body for ``POST /api/requests``."""

    location: LatLng
    items: Annotated[dict[SupplyItem, Quantity], Field(min_length=1, max_length=len(SupplyItem))]
    priority: Priority = Priority.MEDIUM
    deadline_hours: Annotated[int, Field(ge=1, le=72)] = 12
    notes: Annotated[str, Field(max_length=MAX_NOTES_CHARS)] = ""

    @field_validator("notes")
    @classmethod
    def _strip_control_chars(cls, v: str) -> str:
        """Drop control characters (keeps newlines/tabs) before the text goes anywhere."""
        return "".join(ch for ch in v if ch in "\n\t" or ch.isprintable())


class ReliefRequest(ReliefRequestIn):
    id: Identifier
    created_at: AwareDatetime

    @property
    def total_units(self) -> int:
        return sum(self.items.values())


class Depot(_Frozen):
    id: Identifier
    name: Name
    location: LatLng
    stock: dict[SupplyItem, Stock]


class Vehicle(_Frozen):
    id: Identifier
    name: Name
    location: LatLng
    capacity_units: Annotated[int, Field(gt=0, le=50_000)]
    status: VehicleStatus = VehicleStatus.IDLE
    route_id: Identifier | None = None
    progress_index: Annotated[int, Field(ge=0)] = 0


class HazardZone(_Frozen):
    """A single polygon (exterior ring, ``(lng, lat)`` pairs, GeoJSON order)."""

    id: Identifier
    ring: Annotated[tuple[tuple[float, float], ...], Field(min_length=4, max_length=5_000)]
    severity: Severity
    reason: Annotated[str, Field(max_length=200)]
    starts_at: AwareDatetime
    expires_at: AwareDatetime

    def is_active(self, now: datetime) -> bool:
        return self.starts_at <= now < self.expires_at


class RoutePlan(_Frozen):
    id: Identifier
    path: Annotated[tuple[LatLng, ...], Field(min_length=2, max_length=10_000)]
    distance_km: Annotated[float, Field(ge=0)]
    duration_min: Annotated[float, Field(ge=0)]
    strategy: RoutingStrategy
    hazard_clearance_km: Annotated[float, Field(ge=0)] | None = None
    stop_indices: tuple[Annotated[int, Field(ge=0)], ...] = ()
    """Index into ``path`` at which each planned stop (pickup/delivery) is reached."""


class RouteCandidate(_Frozen):
    """A route as returned by a routing provider, before any safety check."""

    path: Annotated[tuple[LatLng, ...], Field(min_length=2, max_length=10_000)]
    distance_km: Annotated[float, Field(ge=0)]
    duration_min: Annotated[float, Field(ge=0)]


class RouteDecision(_Frozen):
    status: RouteStatus
    route: RoutePlan | None = None
    reason: Annotated[str, Field(max_length=300)]
    candidates_considered: Annotated[int, Field(ge=0)] = 0


class DispatchOrder(_Frozen):
    id: Identifier
    request_id: Identifier
    depot_id: Identifier
    vehicle_id: Identifier | None
    items: dict[SupplyItem, Quantity]
    status: OrderStatus
    reason: Annotated[str, Field(max_length=300)]
    route: RoutePlan | None = None
    destination: LatLng
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @property
    def units(self) -> int:
        return sum(self.items.values())


class AuditEvent(_Frozen):
    """Append-only, hash-chained decision record."""

    seq: Annotated[int, Field(ge=0)]
    timestamp: AwareDatetime
    actor: Annotated[str, Field(max_length=64)]
    action: Annotated[str, Field(max_length=64)]
    entity_id: Annotated[str, Field(max_length=64)]
    inputs_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    outcome: Annotated[str, Field(max_length=64)]
    reason: Annotated[str, Field(max_length=300)]
    prev_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Rationale(_Frozen):
    """Schema the coordinator LLM must return; anything else is discarded."""

    summary: Annotated[str, Field(min_length=1, max_length=600)]


class AgentStep(_Frozen):
    """One step of the ADK workflow as seen in its event stream (author + small output summary)."""

    author: Annotated[str, Field(max_length=64)]
    output: Annotated[str, Field(max_length=200)]


class DispatchResult(_Frozen):
    request: ReliefRequest
    orders: tuple[DispatchOrder, ...]
    shortages: dict[SupplyItem, Quantity]
    rationale: str
    rationale_source: Annotated[str, Field(pattern=r"^(llm|template)$")]
    llm_calls: Annotated[int, Field(ge=0)]
    agent_trace: tuple[AgentStep, ...] = ()
