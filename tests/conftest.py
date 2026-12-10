"""Shared fixtures. Everything here is offline and deterministic."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest
import shapely

from app.models import HazardZone, LatLng, Severity
from app.tools.geo import LocalProjection
from app.tools.routing import RoutingLimits

T0 = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
ORIGIN = LatLng(lat=20.0, lng=85.5)
PROJ = LocalProjection(ORIGIN)


def rect_hazard(
    center: LatLng,
    width_km: float,
    height_km: float,
    *,
    hid: str = "hz",
    starts: datetime = T0,
    ttl: timedelta = timedelta(hours=1),
    severity: Severity = Severity.SEVERE,
) -> HazardZone:
    """An axis-aligned rectangle of exact metric size, centred on ``center``."""
    cx, cy = PROJ.to_km(shapely.Point(center.lng, center.lat)).coords[0]
    box = shapely.box(cx - width_km / 2, cy - height_km / 2, cx + width_km / 2, cy + height_km / 2)
    ring = tuple((float(x), float(y)) for x, y in PROJ.to_lnglat(box).exterior.coords)
    return HazardZone(
        id=hid, ring=ring, severity=severity, reason="test", starts_at=starts, expires_at=starts + ttl
    )


def square_hazard(center: LatLng, area_km2: float, **kw: object) -> HazardZone:
    side = math.sqrt(area_km2)
    return rect_hazard(center, side, side, **kw)  # type: ignore[arg-type]


def offset(p: LatLng, east_km: float = 0.0, north_km: float = 0.0) -> LatLng:
    x, y = PROJ.to_km(shapely.Point(p.lng, p.lat)).coords[0]
    lng, lat = PROJ.to_lnglat(shapely.Point(x + east_km, y + north_km)).coords[0]
    return LatLng(lat=lat, lng=lng)


@pytest.fixture
def limits() -> RoutingLimits:
    return RoutingLimits(
        avoid_max_area_km2=200.0,
        avoid_max_extent_km=20.0,
        avoid_max_route_km=150.0,
        alternatives_max_route_km=100.0,
        alternatives_count=3,
    )
