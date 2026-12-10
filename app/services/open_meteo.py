"""Live weather: Open-Meteo forecast API, one multi-location GET per chunk of the grid, cached.

``latitude``/``longitude`` are comma-separated lists; the API then answers with a JSON array in
request order (a single object for one location). Requests carry coordinates rounded to
``cache_coord_decimals``; the cache key is those rounded coordinates, so the whole grid is fetched
at most once per ``cache_ttl_seconds`` and concurrent callers share one in-flight load.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Sequence
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.config import Settings
from app.models import LatLng, WeatherSample
from app.services.cache import TTLCache
from app.services.http import OutboundHttp, UpstreamError
from app.services.metrics import Metrics, Outcome
from app.services.protocols import WeatherUnavailableError

__all__ = ["OpenMeteoWeather", "WeatherUnavailableError", "parse_locations"]

SERVICE = "open_meteo"
CURRENT_VARIABLES = "wind_gusts_10m,precipitation,weather_code"
# 100 points per request keeps the URL near 1.6 KB at 2-decimal coordinates (far below common 8 KB
# server limits) and matches the 100-coordinate cap Open-Meteo documents for its elevation API.
CHUNK_SIZE = 100


class _External(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _Current(_External):
    wind_gusts_10m: Annotated[float, Field(ge=0, le=500)]
    precipitation: Annotated[float, Field(ge=0, le=1000)]
    weather_code: Annotated[int, Field(ge=0, le=99)]


class _Location(_External):
    current: _Current


_PAYLOAD: TypeAdapter[list[_Location] | _Location] = TypeAdapter(list[_Location] | _Location)


def parse_locations(raw: bytes, expected: int) -> list[_Current]:
    """Parse one Open-Meteo response into readings, in request order; raise ``ValueError`` if unusable."""
    parsed = _PAYLOAD.validate_json(raw)
    items = parsed if isinstance(parsed, list) else [parsed]
    if len(items) != expected:
        raise ValueError(f"expected {expected} locations, got {len(items)}")
    return [item.current for item in items]


def _chunks[T](seq: Sequence[T], size: int) -> list[Sequence[T]]:
    return [seq[i : i + size] for i in range(0, len(seq), size)]


class OpenMeteoWeather:
    """``WeatherProvider`` backed by Open-Meteo (no API key)."""

    def __init__(self, settings: Settings, http: OutboundHttp, metrics: Metrics) -> None:
        self._url = settings.open_meteo_base_url
        self._decimals = settings.cache_coord_decimals
        self._http = http
        self._metrics = metrics
        self._cache: TTLCache[tuple[_Current, ...]] = TTLCache(
            ttl_seconds=settings.cache_ttl_seconds, service=SERVICE, metrics=metrics
        )

    async def sample(self, points: Sequence[LatLng]) -> list[WeatherSample]:
        if not points:
            return []
        rounded = [(round(p.lat, self._decimals), round(p.lng, self._decimals)) for p in points]
        key = hashlib.sha256(repr(rounded).encode()).hexdigest()
        readings = await self._cache.get_or_load(key, lambda: self._fetch(rounded))
        return [
            WeatherSample(
                location=p,
                wind_gusts_kmh=r.wind_gusts_10m,
                precipitation_mm=r.precipitation,
                weather_code=r.weather_code,
            )
            for p, r in zip(points, readings, strict=True)
        ]

    async def _fetch(self, rounded: list[tuple[float, float]]) -> tuple[_Current, ...]:
        parts = await asyncio.gather(*(self._fetch_chunk(c) for c in _chunks(rounded, CHUNK_SIZE)))
        return tuple(r for part in parts for r in part)

    async def _fetch_chunk(self, coords: Sequence[tuple[float, float]]) -> list[_Current]:
        params = {
            "latitude": ",".join(str(lat) for lat, _ in coords),
            "longitude": ",".join(str(lng) for _, lng in coords),
            "current": CURRENT_VARIABLES,
            "wind_speed_unit": "kmh",
            "precipitation_unit": "mm",
        }
        try:
            resp = await self._http.request(SERVICE, "GET", self._url, params=params)
        except UpstreamError as exc:
            raise WeatherUnavailableError(str(exc)) from exc
        try:
            return parse_locations(resp.content, len(coords))
        except ValueError as exc:  # pydantic.ValidationError is a ValueError
            self._metrics.incr(SERVICE, Outcome.ERROR)
            raise WeatherUnavailableError("open_meteo: malformed response") from exc
