"""Live routing: openrouteservice directions (GeoJSON), rate-limited, cached, single-flight.

* ``POST {ors_base_url}/v2/directions/{ors_profile}/geojson``; the raw key goes in the
  ``Authorization`` header, never in the URL.
* An outbound token bucket keeps us within ``ors_requests_per_minute``: when no token is free
  within ``max_wait_s`` the call fails fast with ``RoutingUnavailableError`` instead of queueing.
* Every failure (quota, 4xx/5xx, timeout, malformed body) becomes ``RoutingUnavailableError``
  with a message that is safe to show and log.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from typing import Annotated, Any, Literal

import shapely
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from shapely import MultiPolygon, Polygon
from shapely.geometry import mapping

from app.config import Settings
from app.models import LatLng, RouteCandidate
from app.services.cache import TTLCache
from app.services.clock import monotonic
from app.services.http import OutboundHttp, UpstreamError
from app.services.metrics import Metrics, Outcome
from app.services.protocols import RoutingUnavailableError
from app.services.ratelimit import TokenBucket

SERVICE = "ors"
MAX_PATH_POINTS = 2000
WEIGHT_FACTOR = 1.4
SHARE_FACTOR = 0.6
COORD_DECIMALS = 6


class _External(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _Summary(_External):
    # ORS omits zero-valued fields (e.g. origin == destination), hence the defaults.
    distance: Annotated[float, Field(ge=0)] = 0.0
    duration: Annotated[float, Field(ge=0)] = 0.0


class _Properties(_External):
    summary: _Summary


class _LineString(_External):
    type: Literal["LineString"]
    coordinates: Annotated[
        list[Annotated[list[float], Field(min_length=2, max_length=3)]], Field(min_length=2)
    ]


class _Feature(_External):
    geometry: _LineString
    properties: _Properties


class _FeatureCollection(_External):
    type: Literal["FeatureCollection"]
    features: Annotated[list[_Feature], Field(min_length=1)]


def quota_bucket(per_minute: int, *, time_fn: Callable[[], float] = monotonic) -> TokenBucket:
    """Bucket whose worst case in any 60 s window is ``per_minute`` requests (for ``per_minute`` >= 2).

    A full bucket allows a burst of ``capacity``; refilling at ``(per_minute - capacity) / 60`` per
    second then adds at most the remainder of the minute's quota.
    """
    capacity = max(1, per_minute // 4)
    return TokenBucket(rate_per_sec=max(1, per_minute - capacity) / 60.0, capacity=capacity, time_fn=time_fn)


def downsample(coords: Sequence[Sequence[float]], max_points: int = MAX_PATH_POINTS) -> list[Sequence[float]]:
    """Evenly thin ``coords`` to at most ``max_points``, always keeping both endpoints."""
    n = len(coords)
    if n <= max_points:
        return list(coords)
    step = (n - 1) / (max_points - 1)
    return [coords[round(i * step)] for i in range(max_points)]


def avoid_geojson(avoid: Sequence[Polygon]) -> dict[str, Any] | None:
    """Union the avoid areas into one GeoJSON MultiPolygon (6-decimal grid); None if nothing remains."""
    merged = shapely.set_precision(shapely.unary_union(list(avoid)), 10**-COORD_DECIMALS)
    polygons = [g for g in shapely.get_parts(merged) if isinstance(g, Polygon) and not g.is_empty]
    return dict(mapping(MultiPolygon(polygons))) if polygons else None


def build_body(
    origin: LatLng,
    destination: LatLng,
    *,
    avoid: Sequence[Polygon] | None,
    alternatives: int,
    max_alternatives: int,
) -> dict[str, Any]:
    """Directions request body: ``[lng, lat]`` order, no turn instructions, optional avoid/alternatives."""
    body: dict[str, Any] = {
        "coordinates": [
            [round(origin.lng, COORD_DECIMALS), round(origin.lat, COORD_DECIMALS)],
            [round(destination.lng, COORD_DECIMALS), round(destination.lat, COORD_DECIMALS)],
        ],
        "instructions": False,
    }
    area = avoid_geojson(avoid) if avoid else None
    if area is not None:
        body["options"] = {"avoid_polygons": area}
    if alternatives > 1:
        body["alternative_routes"] = {
            "target_count": min(alternatives, max_alternatives),
            "weight_factor": WEIGHT_FACTOR,
            "share_factor": SHARE_FACTOR,
        }
    return body


def parse_routes(raw: bytes) -> list[RouteCandidate]:
    """GeoJSON FeatureCollection -> candidates (m -> km, s -> min, long paths downsampled)."""
    collection = _FeatureCollection.model_validate_json(raw)
    return [
        RouteCandidate(
            path=tuple(LatLng(lat=c[1], lng=c[0]) for c in downsample(f.geometry.coordinates)),
            distance_km=round(f.properties.summary.distance / 1000.0, 3),
            duration_min=round(f.properties.summary.duration / 60.0, 2),
        )
        for f in collection.features
    ]


def _avoid_digest(avoid: Sequence[Polygon] | None) -> str:
    if not avoid:
        return "-"
    wkb = b"".join(shapely.to_wkb(shapely.normalize(p)) for p in avoid)
    return hashlib.sha256(wkb).hexdigest()[:16]


class OrsRouter:
    """``RouteProvider`` backed by openrouteservice."""

    def __init__(
        self,
        settings: Settings,
        http: OutboundHttp,
        metrics: Metrics,
        *,
        bucket: TokenBucket | None = None,
        max_wait_s: float = 2.0,
    ) -> None:
        if settings.ors_api_key is None:
            raise ValueError("ORS_API_KEY is required for live routing")
        self._key = settings.ors_api_key
        self._url = f"{settings.ors_base_url.rstrip('/')}/v2/directions/{settings.ors_profile}/geojson"
        self._max_alternatives = settings.ors_alternatives_count
        self._decimals = settings.cache_coord_decimals
        self._http = http
        self._metrics = metrics
        self._bucket = bucket or quota_bucket(settings.ors_requests_per_minute)
        self._max_wait = max_wait_s
        self._cache: TTLCache[tuple[RouteCandidate, ...]] = TTLCache(
            ttl_seconds=settings.cache_ttl_seconds, service=SERVICE, metrics=metrics
        )

    async def _take_token(self) -> None:
        if not await self._bucket.acquire(self._max_wait):
            self._metrics.incr(SERVICE, Outcome.ERROR)
            raise RoutingUnavailableError("openrouteservice rate limit reached; try again shortly")

    async def directions(
        self,
        origin: LatLng,
        destination: LatLng,
        *,
        avoid: Sequence[Polygon] | None,
        alternatives: int,
    ) -> list[RouteCandidate]:
        d = self._decimals
        key = (
            f"{round(origin.lat, d)},{round(origin.lng, d)}>{round(destination.lat, d)},"
            f"{round(destination.lng, d)}|{_avoid_digest(avoid)}|{alternatives}"
        )
        # The body (union + encoding of the avoid areas) is only built on a cache miss.
        routes = await self._cache.get_or_load(
            key,
            lambda: self._fetch(
                build_body(
                    origin,
                    destination,
                    avoid=avoid,
                    alternatives=alternatives,
                    max_alternatives=self._max_alternatives,
                )
            ),
        )
        return list(routes[: max(1, alternatives)])

    async def _fetch(self, body: dict[str, Any]) -> tuple[RouteCandidate, ...]:
        headers = {
            "Authorization": self._key.get_secret_value(),
            "Accept": "application/json, application/geo+json",
        }
        try:
            resp = await self._http.request(
                SERVICE, "POST", self._url, json=body, headers=headers, before_attempt=self._take_token
            )
        except UpstreamError as exc:
            raise RoutingUnavailableError(f"openrouteservice unavailable ({exc.detail})") from exc
        try:
            return tuple(parse_routes(resp.content))
        except ValidationError as exc:
            self._metrics.incr(SERVICE, Outcome.ERROR)
            raise RoutingUnavailableError("openrouteservice returned a malformed route") from exc
