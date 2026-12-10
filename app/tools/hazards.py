"""Weather grid -> hazard polygons, and the merged hazard index used for route checks."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import shapely
from shapely import Polygon, prepared
from shapely.geometry.base import BaseGeometry

from app.models import HazardZone, LatLng, Severity, WeatherSample
from app.tools.geo import LocalProjection

_SEVERITY_RANK = {Severity.MODERATE: 1, Severity.SEVERE: 2, Severity.EXTREME: 3}


@dataclass(frozen=True, slots=True)
class HazardThresholds:
    wind_gust_kmh: float
    precipitation_mm: float
    weather_codes: frozenset[int]


def grid_points(min_lat: float, max_lat: float, min_lng: float, max_lng: float, step: float) -> list[LatLng]:
    """Cell centres covering the bbox, row-major, rounded to 4 dp for stable cache keys."""
    points: list[LatLng] = []
    n_lat = max(1, round((max_lat - min_lat) / step))
    n_lng = max(1, round((max_lng - min_lng) / step))
    for i in range(n_lat):
        for j in range(n_lng):
            lat = round(min_lat + (i + 0.5) * step, 4)
            lng = round(min_lng + (j + 0.5) * step, 4)
            points.append(LatLng(lat=lat, lng=lng))
    return points


def classify(sample: WeatherSample, t: HazardThresholds) -> tuple[Severity, str] | None:
    """Return (severity, reason) if the reading crosses any threshold, else ``None``.

    Severity = number of independent triggers (gust, precipitation, weather code).
    """
    reasons: list[str] = []
    if sample.wind_gusts_kmh >= t.wind_gust_kmh:
        reasons.append(f"gusts {sample.wind_gusts_kmh:.0f} km/h")
    if sample.precipitation_mm >= t.precipitation_mm:
        reasons.append(f"rain {sample.precipitation_mm:.1f} mm")
    if sample.weather_code in t.weather_codes:
        reasons.append(f"WMO code {sample.weather_code}")
    if not reasons:
        return None
    severity = (Severity.MODERATE, Severity.SEVERE, Severity.EXTREME)[len(reasons) - 1]
    return severity, ", ".join(reasons)


def _cell(p: LatLng, step: float) -> Polygon:
    """Grid cell around ``p``. Edges are snapped to 6 dp so neighbours share edges exactly
    (otherwise float error leaves hairline gaps and ``unary_union`` will not merge them)."""
    h = step / 2
    return shapely.box(round(p.lng - h, 6), round(p.lat - h, 6), round(p.lng + h, 6), round(p.lat + h, 6))


def _ring(poly: Polygon) -> tuple[tuple[float, float], ...]:
    return tuple((round(x, 6), round(y, 6)) for x, y in poly.exterior.coords)


def samples_to_hazards(
    samples: Sequence[WeatherSample],
    *,
    step_deg: float,
    thresholds: HazardThresholds,
    now: datetime,
    ttl: timedelta,
    id_prefix: str = "hz",
) -> list[HazardZone]:
    """Flag cells over threshold, merge adjacent cells with ``unary_union``.

    Each merged polygon takes the worst severity of its cells. Holes are dropped
    (conservative: the hazard can only get bigger).
    """
    flagged: list[tuple[Polygon, Severity, str]] = []
    for s in samples:
        hit = classify(s, thresholds)
        if hit is not None:
            flagged.append((_cell(s.location, step_deg), *hit))
    if not flagged:
        return []
    merged = shapely.unary_union([f[0] for f in flagged])
    polygons: list[Polygon] = list(getattr(merged, "geoms", [merged]))
    zones: list[HazardZone] = []
    for poly in sorted(polygons, key=lambda p: p.bounds):
        members = [f for f in flagged if poly.intersects(f[0].centroid)]
        worst = max(members, key=lambda f: _SEVERITY_RANK[f[1]])
        ring = _ring(Polygon(poly.exterior))
        # Content-derived id: the same storm footprint keeps its id across refreshes, so clients
        # do not re-announce it and stored rows do not churn.
        digest = hashlib.sha256(json.dumps([worst[1].value, ring]).encode()).hexdigest()[:10]
        zones.append(
            HazardZone(
                id=f"{id_prefix}-{digest}",
                ring=ring,
                severity=worst[1],
                reason=worst[2][:200],
                starts_at=now,
                expires_at=now + ttl,
            )
        )
    return zones


def active_hazards(hazards: Iterable[HazardZone], now: datetime) -> list[HazardZone]:
    return [h for h in hazards if h.is_active(now)]


def polygon_of(h: HazardZone) -> Polygon:
    return Polygon(h.ring)


class HazardIndex:
    """Active hazards merged, buffered and ``prepared`` ONCE, then queried many times."""

    def __init__(
        self,
        hazards: Iterable[HazardZone],
        *,
        now: datetime,
        buffer_km: float,
        proj: LocalProjection,
    ):
        self.zones = active_hazards(hazards, now)
        self.proj = proj
        self.buffer_km = buffer_km
        raw = shapely.unary_union([polygon_of(h) for h in self.zones]) if self.zones else Polygon()
        self.raw: BaseGeometry = raw
        self.buffered: BaseGeometry = proj.buffer_km(raw, buffer_km) if self.zones else Polygon()
        self._prepared = prepared.prep(self.buffered)

    @property
    def empty(self) -> bool:
        return not self.zones

    def intersects(self, geom: BaseGeometry) -> bool:
        """True if ``geom`` touches/enters any active hazard or its safety buffer."""
        return not self.empty and bool(self._prepared.intersects(geom))

    def clearance_km(self, geom: BaseGeometry) -> float | None:
        """Distance from ``geom`` to the nearest raw (unbuffered) hazard; ``None`` if no hazards."""
        return None if self.empty else self.proj.distance_km(geom, self.raw)

    def buffered_polygons(self) -> list[Polygon]:
        """The buffered hazards as separate polygons (what ``avoid_polygons`` receives)."""
        if self.empty:
            return []
        return list(getattr(self.buffered, "geoms", [self.buffered]))
