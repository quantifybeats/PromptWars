"""Pure geometry helpers.

Metric operations (area, extent, buffer, clearance) use a local *equirectangular*
projection centred on the operating region's centroid::

    x_km = R * radians(lng - lng0) * cos(radians(lat0))
    y_km = R * radians(lat - lat0)

Over a region a few hundred km wide this is accurate to well under 1 % — ample for
hazard buffers measured in km — and avoids a pyproj dependency. Distances between
points use the haversine formula.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from numpy.typing import NDArray
from shapely.geometry.base import BaseGeometry

from app.models import LatLng

EARTH_RADIUS_KM = 6371.0088


def haversine_km(a: LatLng, b: LatLng) -> float:
    """Great-circle distance in km."""
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lng - a.lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def path_length_km(path: tuple[LatLng, ...] | list[LatLng]) -> float:
    return sum(haversine_km(path[i], path[i + 1]) for i in range(len(path) - 1))


@dataclass(frozen=True, slots=True)
class LocalProjection:
    """Equirectangular projection around ``origin`` (see module docstring)."""

    origin: LatLng

    @property
    def _kx(self) -> float:
        return EARTH_RADIUS_KM * math.radians(1.0) * math.cos(math.radians(self.origin.lat))

    @property
    def _ky(self) -> float:
        return EARTH_RADIUS_KM * math.radians(1.0)

    def _fwd(self, c: NDArray[np.float64]) -> NDArray[np.float64]:
        out = np.empty_like(c)
        out[:, 0] = (c[:, 0] - self.origin.lng) * self._kx
        out[:, 1] = (c[:, 1] - self.origin.lat) * self._ky
        return out

    def _inv(self, c: NDArray[np.float64]) -> NDArray[np.float64]:
        out = np.empty_like(c)
        out[:, 0] = c[:, 0] / self._kx + self.origin.lng
        out[:, 1] = c[:, 1] / self._ky + self.origin.lat
        return out

    def to_km(self, geom: BaseGeometry) -> BaseGeometry:
        """Project a ``(lng, lat)`` geometry to local km coordinates."""
        return shapely.transform(geom, self._fwd)

    def to_lnglat(self, geom: BaseGeometry) -> BaseGeometry:
        return shapely.transform(geom, self._inv)

    def area_km2(self, geom: BaseGeometry) -> float:
        return float(self.to_km(geom).area)

    def extent_km(self, geom: BaseGeometry) -> float:
        """Largest side of the geometry's bounding box, in km."""
        minx, miny, maxx, maxy = self.to_km(geom).bounds
        return float(max(maxx - minx, maxy - miny))

    def buffer_km(self, geom: BaseGeometry, km: float) -> BaseGeometry:
        if km <= 0:
            return geom
        return self.to_lnglat(self.to_km(geom).buffer(km))

    def distance_km(self, a: BaseGeometry, b: BaseGeometry) -> float:
        return float(self.to_km(a).distance(self.to_km(b)))


def line_of(path: tuple[LatLng, ...] | list[LatLng]) -> shapely.LineString:
    return shapely.LineString([(p.lng, p.lat) for p in path])
