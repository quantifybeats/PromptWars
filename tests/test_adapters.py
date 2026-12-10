"""Live adapters vs. recorded fixtures: httpx.MockTransport and an in-memory Firestore fake. No network."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import random
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import shapely
from google.api_core.exceptions import Aborted, AlreadyExists
from google.genai import types
from pydantic import SecretStr

from app.config import Settings
from app.models import (
    DispatchOrder,
    LatLng,
    OrderStatus,
    RoutePlan,
    RoutingStrategy,
    SupplyItem,
)
from app.services.firestore_repo import (
    DEPOTS,
    FirestoreRepository,
    from_doc,
    hazards_from_doc,
    hazards_to_doc,
    idempotency_doc_id,
    to_doc,
)
from app.services.gemini import build_gemini
from app.services.http import HostNotAllowedError, OutboundHttp, UpstreamError, redact_url_or_headers
from app.services.live import build_live
from app.services.metrics import Metrics, Outcome
from app.services.open_meteo import OpenMeteoWeather, WeatherUnavailableError, parse_locations
from app.services.ors import MAX_PATH_POINTS, OrsRouter, build_body, downsample, parse_routes, quota_bucket
from app.services.protocols import ConflictError, Repository, RoutingUnavailableError
from app.services.ratelimit import TokenBucket
from app.tools.audit import build_event
from tests.conftest import T0, rect_hazard

FIXTURES = Path(__file__).parent / "fixtures"
ORS_KEY = "test-ors-key"  # placeholder test value
GOOGLE_KEY = "test-google-key"  # placeholder test value
BBSR = LatLng(lat=20.2961, lng=85.8245)
CTC = LatLng(lat=20.4625, lng=85.8828)

Handler = Callable[[httpx.Request], httpx.Response]


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def live_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "simulation_mode": False,
        "google_api_key": SecretStr(GOOGLE_KEY),
        "ors_api_key": SecretStr(ORS_KEY),
        "operator_token": SecretStr("op-token-" + "x" * 32),
        "gcp_project": "demo-reliefswarm",
        "http_max_retries": 2,
    }
    return Settings(**(base | overrides))


class Recorder:
    """MockTransport handler that records every request and replies from a script."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.requests: list[httpx.Request] = []
        self._script = list(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        nxt = self._script.pop(0) if len(self._script) > 1 else self._script[0]
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def make_http(
    handler: Handler, settings: Settings | None = None, metrics: Metrics | None = None
) -> tuple[OutboundHttp, Metrics, list[float]]:
    metrics = metrics or Metrics()
    sleeps: list[float] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)

    http = OutboundHttp(
        settings or live_settings(),
        metrics,
        rng=random.Random(1),
        sleep=fake_sleep,
        transport=httpx.MockTransport(handler),
    )
    return http, metrics, sleeps


# --- OutboundHttp ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/v1/forecast",
        "http://api.open-meteo.com/v1/forecast",  # not https
        "https://user@api.open-meteo.com/v1/forecast",  # userinfo
        "https://169.254.169.254/computeMetadata/v1/",  # cloud metadata endpoint
    ],
)
async def test_refuses_urls_outside_allowlist_without_any_io(url: str) -> None:
    rec = Recorder(httpx.Response(200))
    http, metrics, _ = make_http(rec)
    with pytest.raises(HostNotAllowedError):
        await http.request("svc", "GET", url)
    assert rec.requests == []
    assert metrics.snapshot() == {}
    await http.aclose()


def test_redact_masks_credentials_in_urls_and_headers() -> None:
    url = redact_url_or_headers("https://me:pw@api.example.org/p?key=SECRET&lat=1,2&apikey=S2")
    assert "SECRET" not in url
    assert "S2" not in url
    assert "pw" not in url
    assert "lat=1,2" in url
    assert redact_url_or_headers({"Authorization": "SECRET", "Accept": "x"}) == {
        "Authorization": "***",
        "Accept": "x",
    }


async def test_retries_503_then_succeeds_with_jittered_backoff() -> None:
    rec = Recorder(httpx.Response(503), httpx.Response(503), httpx.Response(200, json={"ok": True}))
    http, metrics, sleeps = make_http(rec)
    resp = await http.request("svc", "GET", "https://api.open-meteo.com/v1/forecast")
    assert resp.json() == {"ok": True}
    assert len(rec.requests) == 3
    assert len(sleeps) == 2
    assert 0 <= sleeps[0] <= 0.5
    assert 0 <= sleeps[1] <= 1.0
    assert metrics.snapshot() == {"svc": {"error": 2, "ok": 1}}


async def test_timeouts_and_transport_errors_are_retried_then_raise() -> None:
    rec = Recorder(httpx.ConnectError("boom"), httpx.ReadTimeout("slow"))
    http, metrics, sleeps = make_http(rec)
    with pytest.raises(UpstreamError) as exc_info:
        await http.request("svc", "GET", "https://api.open-meteo.com/v1/forecast")
    assert exc_info.value.status is None
    assert exc_info.value.detail == "timeout"
    assert len(rec.requests) == 3
    assert len(sleeps) == 2
    assert metrics.get("svc", Outcome.ERROR) == 3


async def test_client_errors_are_not_retried() -> None:
    rec = Recorder(httpx.Response(400, json={"error": True}))
    http, _, sleeps = make_http(rec)
    with pytest.raises(UpstreamError) as exc_info:
        await http.request("svc", "GET", "https://api.open-meteo.com/v1/forecast")
    assert exc_info.value.status == 400
    assert len(rec.requests) == 1
    assert sleeps == []


async def test_redirects_are_not_followed() -> None:
    rec = Recorder(httpx.Response(302, headers={"Location": "https://evil.example.com/"}))
    http, _, _ = make_http(rec)
    with pytest.raises(UpstreamError, match="HTTP 302"):
        await http.request("svc", "GET", "https://api.open-meteo.com/v1/forecast")
    assert [r.url.host for r in rec.requests] == ["api.open-meteo.com"]


# --- Open-Meteo ------------------------------------------------------------------------------------

GRID = [LatLng(lat=19.2, lng=84.6), LatLng(lat=19.4, lng=84.8), LatLng(lat=19.6, lng=85.0)]


async def test_open_meteo_single_multi_location_request_preserves_order() -> None:
    rec = Recorder(httpx.Response(200, content=fixture_bytes("open_meteo_multi.json")))
    http, metrics, _ = make_http(rec)
    weather = OpenMeteoWeather(live_settings(), http, metrics)
    samples = await weather.sample(GRID)
    assert len(rec.requests) == 1
    params = rec.requests[0].url.params
    assert params["latitude"] == "19.2,19.4,19.6"
    assert params["longitude"] == "84.6,84.8,85.0"
    assert params["current"] == "wind_gusts_10m,precipitation,weather_code"
    assert [s.location for s in samples] == GRID
    assert [(s.wind_gusts_kmh, s.precipitation_mm, s.weather_code) for s in samples] == [
        (22.3, 0.0, 2),
        (96.1, 14.2, 95),
        (41.0, 3.5, 63),
    ]


async def test_open_meteo_cache_hit_and_single_flight() -> None:
    gate = asyncio.Event()
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await gate.wait()
        return httpx.Response(200, content=fixture_bytes("open_meteo_multi.json"))

    metrics = Metrics()
    http = OutboundHttp(
        live_settings(), metrics, rng=random.Random(1), transport=httpx.MockTransport(handler)
    )
    weather = OpenMeteoWeather(live_settings(), http, metrics)
    tasks = [asyncio.create_task(weather.sample(GRID)) for _ in range(5)]
    await asyncio.sleep(0.01)
    gate.set()
    results = await asyncio.gather(*tasks)
    assert all(r == results[0] for r in results)
    nearby = [LatLng(lat=p.lat + 0.001, lng=p.lng - 0.001) for p in GRID]  # same 2-decimal cache key
    again = await weather.sample(nearby)
    assert [s.location for s in again] == nearby
    assert len(calls) == 1
    assert metrics.snapshot() == {"open_meteo": {"hit": 5, "miss": 1, "ok": 1}}


async def test_open_meteo_chunks_large_grids_and_keeps_order() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        lats = request.url.params["latitude"].split(",")
        body = [
            {"current": {"wind_gusts_10m": float(lat), "precipitation": 0.0, "weather_code": 0}}
            for lat in lats
        ]
        return httpx.Response(200, json=body)

    http, metrics, _ = make_http(handler)
    points = [LatLng(lat=i / 10, lng=85.0) for i in range(150)]
    samples = await OpenMeteoWeather(live_settings(), http, metrics).sample(points)
    assert [s.wind_gusts_kmh for s in samples] == [p.lat for p in points]
    assert metrics.get("open_meteo", Outcome.OK) == 2  # 100 + 50 points


async def test_open_meteo_single_location_object_and_empty_input() -> None:
    one = json.loads(fixture_bytes("open_meteo_multi.json"))[0]
    rec = Recorder(httpx.Response(200, json=one))
    http, metrics, _ = make_http(rec)
    weather = OpenMeteoWeather(live_settings(), http, metrics)
    assert await weather.sample([]) == []
    assert [s.weather_code for s in await weather.sample(GRID[:1])] == [2]
    assert len(rec.requests) == 1


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b'[{"current": {"wind_gusts_10m": 1.0, "precipitation": 0.0}}]',  # missing weather_code
        b'[{"current": {"wind_gusts_10m": -5, "precipitation": 0.0, "weather_code": 1}}]',  # negative gust
        b'[{"current": {"wind_gusts_10m": 5, "precipitation": 0.0, "weather_code": 1}}]',  # 1 of 3 locations
        b'{"error": true, "reason": "Latitude must be in range of -90 to 90"}',
    ],
)
async def test_open_meteo_rejects_malformed_payloads(payload: bytes) -> None:
    rec = Recorder(httpx.Response(200, content=payload))
    http, metrics, _ = make_http(rec)
    with pytest.raises(WeatherUnavailableError, match="malformed"):
        await OpenMeteoWeather(live_settings(), http, metrics).sample(GRID)
    assert metrics.get("open_meteo", Outcome.ERROR) == 1


def test_parse_locations_counts_must_match() -> None:
    with pytest.raises(ValueError, match="expected 2"):
        parse_locations(fixture_bytes("open_meteo_multi.json"), 2)


async def test_open_meteo_upstream_failure_is_typed() -> None:
    rec = Recorder(httpx.Response(502))
    http, _, _ = make_http(rec)
    with pytest.raises(WeatherUnavailableError, match="HTTP 502"):
        await OpenMeteoWeather(live_settings(), http, Metrics()).sample(GRID)


# --- openrouteservice ------------------------------------------------------------------------------


def make_router(
    handler: Handler, *, settings: Settings | None = None, bucket: TokenBucket | None = None
) -> tuple[OrsRouter, Metrics, list[float]]:
    settings = settings or live_settings()
    http, metrics, sleeps = make_http(handler, settings)
    return OrsRouter(settings, http, metrics, bucket=bucket, max_wait_s=0.0), metrics, sleeps


def body_of(request: httpx.Request) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(request.content)
    return data


async def test_ors_key_in_header_only_never_in_url_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    rec = Recorder(httpx.Response(503), httpx.Response(200, content=fixture_bytes("ors_route.geojson.json")))
    router, _, _ = make_router(rec)
    with caplog.at_level(logging.DEBUG):
        routes = await router.directions(BBSR, CTC, avoid=None, alternatives=1)
    assert len(routes) == 1
    for req in rec.requests:
        assert req.headers["Authorization"] == ORS_KEY
        assert ORS_KEY not in str(req.url)
        assert str(req.url) == "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson"
    assert caplog.records, "the 503 should have been logged"
    assert ORS_KEY not in caplog.text


async def test_ors_parses_units_and_omits_alternatives_for_single_route() -> None:
    rec = Recorder(httpx.Response(200, content=fixture_bytes("ors_route.geojson.json")))
    router, _, _ = make_router(rec)
    [route] = await router.directions(BBSR, CTC, avoid=None, alternatives=1)
    assert route.distance_km == 24.351
    assert route.duration_min == 30.5
    assert route.path[0] == BBSR
    assert route.path[-1] == CTC
    assert len(route.path) == 5
    body = body_of(rec.requests[0])
    assert body["coordinates"] == [[85.8245, 20.2961], [85.8828, 20.4625]]  # [lng, lat]
    assert "alternative_routes" not in body
    assert "options" not in body
    assert body["instructions"] is False


async def test_ors_alternatives_body_and_candidates() -> None:
    rec = Recorder(httpx.Response(200, content=fixture_bytes("ors_alternatives.geojson.json")))
    router, _, _ = make_router(rec)
    routes = await router.directions(BBSR, CTC, avoid=None, alternatives=3)
    assert [r.distance_km for r in routes] == [24.351, 27.9, 30.12]
    assert body_of(rec.requests[0])["alternative_routes"] == {
        "target_count": 3,
        "weight_factor": 1.4,
        "share_factor": 0.6,
    }


async def test_ors_avoid_polygons_body_is_a_multipolygon() -> None:
    rec = Recorder(httpx.Response(200, content=fixture_bytes("ors_route.geojson.json")))
    router, _, _ = make_router(rec)
    a = shapely.box(85.84, 20.35, 85.86, 20.37)
    b = shapely.box(85.70, 20.30, 85.72, 20.32)
    await router.directions(BBSR, CTC, avoid=[a, b], alternatives=1)
    avoid = body_of(rec.requests[0])["options"]["avoid_polygons"]
    assert avoid["type"] == "MultiPolygon"
    assert len(avoid["coordinates"]) == 2
    ring = avoid["coordinates"][0][0]
    assert ring[0] == ring[-1]
    assert all(len(pt) == 2 for pt in ring)


def test_build_body_drops_degenerate_avoid_area() -> None:
    sliver = shapely.box(85.0, 20.0, 85.0000001, 20.0000001)  # vanishes on the 6-decimal grid
    body = build_body(BBSR, CTC, avoid=[sliver], alternatives=1, max_alternatives=3)
    assert "options" not in body


async def test_ors_429_exhausting_retries_is_routing_unavailable() -> None:
    rec = Recorder(httpx.Response(429, content=fixture_bytes("ors_error_429.json")))
    router, metrics, sleeps = make_router(rec)
    with pytest.raises(RoutingUnavailableError) as exc_info:
        await router.directions(BBSR, CTC, avoid=None, alternatives=1)
    assert "HTTP 429" in str(exc_info.value)
    assert ORS_KEY not in str(exc_info.value)
    assert len(rec.requests) == 3
    assert len(sleeps) == 2
    assert metrics.get("ors", Outcome.ERROR) == 3


async def test_ors_rate_limit_refuses_instead_of_exceeding_quota() -> None:
    rec = Recorder(httpx.Response(200, content=fixture_bytes("ors_route.geojson.json")))
    bucket = TokenBucket(rate_per_sec=1 / 3600, capacity=1)
    router, metrics, _ = make_router(rec, bucket=bucket)
    await router.directions(BBSR, CTC, avoid=None, alternatives=1)
    with pytest.raises(RoutingUnavailableError, match="rate limit"):
        await router.directions(CTC, BBSR, avoid=None, alternatives=1)
    assert len(rec.requests) == 1
    assert metrics.get("ors", Outcome.ERROR) == 1


async def test_ors_cache_hit_and_single_flight() -> None:
    gate = asyncio.Event()
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await gate.wait()
        return httpx.Response(200, content=fixture_bytes("ors_route.geojson.json"))

    metrics = Metrics()
    settings = live_settings()
    http = OutboundHttp(settings, metrics, rng=random.Random(1), transport=httpx.MockTransport(handler))
    router = OrsRouter(settings, http, metrics)
    tasks = [asyncio.create_task(router.directions(BBSR, CTC, avoid=None, alternatives=1)) for _ in range(4)]
    await asyncio.sleep(0.01)
    gate.set()
    await asyncio.gather(*tasks)
    await router.directions(BBSR, CTC, avoid=None, alternatives=1)
    await router.directions(BBSR, CTC, avoid=[shapely.box(85.84, 20.35, 85.86, 20.37)], alternatives=1)
    assert len(calls) == 2  # different avoid geometry -> different cache key
    assert metrics.snapshot() == {"ors": {"hit": 4, "miss": 2, "ok": 2}}


@pytest.mark.parametrize(
    "payload",
    [
        b'{"type": "FeatureCollection", "features": []}',
        b'{"type": "Feature"}',
        b'{"type": "FeatureCollection", "features": [{"geometry": {"type": "Point", "coordinates": [1, 2]},'
        b' "properties": {"summary": {}}}]}',
        b'{"type": "FeatureCollection", "features": [{"geometry": {"type": "LineString",'
        b' "coordinates": [[85, 95], [85, 20]]}, "properties": {"summary": {}}}]}',  # lat 95
    ],
)
async def test_ors_malformed_response_is_routing_unavailable(payload: bytes) -> None:
    rec = Recorder(httpx.Response(200, content=payload))
    router, metrics, _ = make_router(rec)
    with pytest.raises(RoutingUnavailableError, match="malformed"):
        await router.directions(BBSR, CTC, avoid=None, alternatives=1)
    assert metrics.get("ors", Outcome.ERROR) == 1


def test_parse_routes_defaults_missing_summary_fields_to_zero() -> None:
    raw = (
        b'{"type": "FeatureCollection", "features": [{"geometry": {"type": "LineString",'
        b' "coordinates": [[85.8, 20.3, 12.5], [85.8, 20.3, 12.5]]}, "properties": {"summary": {}}}]}'
    )
    [route] = parse_routes(raw)
    assert route.distance_km == 0.0
    assert route.duration_min == 0.0


def test_downsample_keeps_endpoints_and_cap() -> None:
    coords = [[85.0 + i * 1e-5, 20.0] for i in range(5001)]
    thin = downsample(coords)
    assert len(thin) == MAX_PATH_POINTS
    assert thin[0] == coords[0]
    assert thin[-1] == coords[-1]
    assert downsample(coords[:10]) == coords[:10]


def test_quota_bucket_never_exceeds_per_minute_in_any_window() -> None:
    now = [0.0]
    bucket = quota_bucket(40, time_fn=lambda: now[0])
    granted: list[float] = []
    while now[0] <= 180.0:
        if bucket.try_acquire():
            granted.append(now[0])
        else:
            now[0] += 0.05
    worst = max(sum(1 for t in granted if start <= t < start + 60.0) for start in granted)
    assert worst <= 40


def test_ors_requires_key() -> None:
    settings = live_settings().model_copy(update={"ors_api_key": None})
    http, metrics, _ = make_http(Recorder(httpx.Response(200)))
    with pytest.raises(ValueError, match="ORS_API_KEY"):
        OrsRouter(settings, http, metrics)


# --- Gemini ----------------------------------------------------------------------------------------


async def test_build_gemini_targets_ai_studio_without_sdk_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    monkeypatch.delenv("GOOGLE_GENAI_USE_ENTERPRISE", raising=False)
    model = build_gemini(live_settings(gemini_model="gemini-test-model"))
    assert model.model == "gemini-test-model"
    assert model.retry_options == types.HttpRetryOptions(attempts=1)
    assert GOOGLE_KEY not in repr(model)
    assert GOOGLE_KEY not in model.model_dump_json()
    client = model.api_client  # type: ignore[attr-defined]  # builds the genai Client; no network I/O
    assert client.vertexai is False


def test_build_gemini_refuses_vertex_env_and_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "TRUE")
    with pytest.raises(ValueError, match="GOOGLE_GENAI_USE_VERTEXAI"):
        build_gemini(live_settings())
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI")
    with pytest.raises(ValueError, match="GOOGLE_API_KEY"):
        build_gemini(live_settings().model_copy(update={"google_api_key": None}))


# --- Firestore: in-memory fake of the AsyncClient surface the repository uses ----------------------


class FakeSnap:
    def __init__(self, ref: FakeDocRef, data: dict[str, Any] | None) -> None:
        self.reference, self._data = ref, data
        self.id, self.exists = ref.id, data is not None

    def to_dict(self) -> dict[str, Any] | None:
        return copy.deepcopy(self._data)


class FakeDocRef:
    def __init__(self, db: FakeFirestore, collection: str, doc_id: str) -> None:
        self._db, self._coll, self.id = db, collection, doc_id
        self.path = f"{collection}/{doc_id}"

    async def get(self, transaction: object = None) -> FakeSnap:
        return FakeSnap(self, self._db.docs.get(self.path))

    async def create(self, data: dict[str, Any]) -> None:
        if self.path in self._db.docs:
            raise AlreadyExists(self.path)
        self._db.docs[self.path] = copy.deepcopy(data)

    async def set(self, data: dict[str, Any]) -> None:
        self._db.docs[self.path] = copy.deepcopy(data)


class FakeQuery:
    def __init__(self, db: FakeFirestore, collection: str) -> None:
        self._db, self._coll = db, collection
        self._order: tuple[str, bool] | None = None
        self._limit: int | None = None

    def order_by(self, field: str, direction: str = "ASCENDING") -> FakeQuery:
        self._order = (field, direction == "DESCENDING")
        return self

    def limit(self, n: int) -> FakeQuery:
        self._limit = n
        return self

    async def get(self) -> list[FakeSnap]:
        prefix = f"{self._coll}/"
        snaps = [
            FakeSnap(FakeDocRef(self._db, self._coll, p[len(prefix) :]), d)
            for p, d in sorted(self._db.docs.items())
            if p.startswith(prefix)
        ]
        if self._order is not None:
            field, desc = self._order
            snaps.sort(key=lambda s: s._data[field] if s._data else 0, reverse=desc)
        return snaps[: self._limit] if self._limit is not None else snaps


class FakeCollection(FakeQuery):
    def document(self, doc_id: str) -> FakeDocRef:
        return FakeDocRef(self._db, self._coll, doc_id)


class FakeWrites:
    """Buffered writes applied atomically on commit (shared by batch and transaction)."""

    def __init__(self, db: FakeFirestore) -> None:
        self._db = db
        self._ops: list[tuple[str, FakeDocRef, dict[str, Any]]] = []

    def create(self, ref: FakeDocRef, data: dict[str, Any]) -> None:
        self._ops.append(("create", ref, data))

    def set(self, ref: FakeDocRef, data: dict[str, Any]) -> None:
        self._ops.append(("set", ref, data))

    def update(self, ref: FakeDocRef, data: dict[str, Any]) -> None:
        self._ops.append(("update", ref, data))

    async def commit(self) -> None:
        if any(op == "create" and ref.path in self._db.docs for op, ref, _ in self._ops):
            raise AlreadyExists("document exists")
        for op, ref, data in self._ops:
            current = self._db.docs.get(ref.path, {}) if op == "update" else {}
            self._db.docs[ref.path] = current | copy.deepcopy(data)
        self._ops = []


class FakeTransaction(FakeWrites):
    """Implements the hooks ``async_transactional`` (google-cloud-firestore 2.34.2) drives."""

    _max_attempts = 3
    _read_only = False
    _id: bytes | None = None

    def _clean_up(self) -> None:
        self._ops, self._id = [], None

    async def _begin(self, retry_id: bytes | None = None) -> None:
        self._id = b"tx"

    async def _commit(self) -> list[Any]:
        if self._db.abort_commits:
            raise Aborted("contention")
        await self.commit()
        return []

    async def _rollback(self) -> None:
        self._clean_up()


class FakeFirestore:
    def __init__(self) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self.abort_commits = False

    def collection(self, name: str) -> FakeCollection:
        return FakeCollection(self, name)

    def batch(self) -> FakeWrites:
        return FakeWrites(self)

    def transaction(self) -> FakeTransaction:
        return FakeTransaction(self)

    async def get_all(self, refs: list[FakeDocRef], transaction: object = None) -> AsyncIterator[FakeSnap]:
        for ref in reversed(refs):  # the real client does not guarantee order either
            yield await ref.get()


@pytest.fixture
async def repo_db() -> tuple[FirestoreRepository, FakeFirestore, Metrics]:
    db, metrics = FakeFirestore(), Metrics()
    repo = FirestoreRepository(db, metrics)  # type: ignore[arg-type]
    assert await repo.seed_if_empty() is True
    return repo, db, metrics


def make_order(oid: str = "O-1") -> DispatchOrder:
    route = RoutePlan(
        id="R-1", path=(BBSR, CTC), distance_km=24.3, duration_min=30.5, strategy=RoutingStrategy.ALTERNATIVES
    )
    return DispatchOrder(
        id=oid,
        request_id="REQ-1",
        depot_id="D-BBSR",
        vehicle_id="V-01",
        items={SupplyItem.WATER: 100},
        status=OrderStatus.DISPATCHED,
        reason="auto",
        route=route,
        destination=CTC,
        created_at=T0,
        updated_at=T0,
    )


def test_doc_conversions_round_trip() -> None:
    order = make_order()
    doc = to_doc(order)
    assert doc["created_at"] == "2026-12-10T06:00:00Z"
    assert doc["items"] == {"WATER": 100}
    assert from_doc(DispatchOrder, doc) == order
    hz = [rect_hazard(BBSR, 4, 4, hid="hz-1")]
    assert hazards_from_doc(hazards_to_doc(hz)) == hz
    assert hazards_from_doc(None) == []
    assert len(idempotency_doc_id("any / key")) == 64


def test_hazard_doc_size_guard() -> None:
    huge = rect_hazard(BBSR, 4, 4).model_copy(update={"reason": ""})
    with pytest.raises(ValueError, match="too large"):
        hazards_to_doc([huge] * 3000)


async def test_firestore_seed_and_load_state(
    repo_db: tuple[FirestoreRepository, FakeFirestore, Metrics],
) -> None:
    repo, _, metrics = repo_db
    assert isinstance(repo, Repository)
    assert await repo.seed_if_empty() is False
    depots, vehicles, orders, hazards = await repo.load_state()
    assert len(depots) == 4
    assert len(vehicles) == 6
    assert orders == []
    assert hazards == []
    assert {d.id for d in await repo.list_depots()} == {d.id for d in depots}
    assert len(await repo.list_vehicles()) == 6
    assert metrics.get("firestore", Outcome.OK) == 5


async def test_firestore_seed_race_loses_gracefully() -> None:
    db = FakeFirestore()
    db.docs["vehicles/V-01"] = {"seeded": "by another instance"}
    assert await FirestoreRepository(db, Metrics()).seed_if_empty() is False  # type: ignore[arg-type]


async def test_firestore_reserve_release_semantics(
    repo_db: tuple[FirestoreRepository, FakeFirestore, Metrics],
) -> None:
    repo, _, _ = repo_db

    async def water() -> int:
        return next(d for d in await repo.list_depots() if d.id == "D-BBSR").stock[SupplyItem.WATER]

    assert await repo.reserve_stock("O-1", "D-BBSR", {SupplyItem.WATER: 200}) is True
    assert await water() == 1000
    assert await repo.reserve_stock("O-1", "D-BBSR", {SupplyItem.WATER: 200}) is False  # idempotent
    assert await water() == 1000
    with pytest.raises(ConflictError, match="insufficient"):
        await repo.reserve_stock("O-2", "D-BBSR", {SupplyItem.WATER: 5000})
    with pytest.raises(ConflictError, match="unknown depot"):
        await repo.reserve_stock("O-3", "D-NOPE", {SupplyItem.WATER: 1})
    await repo.release_stock("O-1")
    await repo.release_stock("O-1")  # idempotent
    await repo.release_stock("O-404")  # unknown: no-op
    assert await water() == 1200


async def test_firestore_transaction_contention_becomes_conflict(
    repo_db: tuple[FirestoreRepository, FakeFirestore, Metrics],
) -> None:
    repo, db, _ = repo_db
    db.abort_commits = True
    with pytest.raises(ConflictError, match="contention"):
        await repo.reserve_stock("O-1", "D-BBSR", {SupplyItem.WATER: 1})


async def test_firestore_audit_chain(repo_db: tuple[FirestoreRepository, FakeFirestore, Metrics]) -> None:
    repo, db, _ = repo_db
    kw: dict[str, Any] = {
        "actor": "a",
        "action": "x",
        "entity_id": "e",
        "inputs": {},
        "outcome": "ok",
        "reason": "r",
    }
    assert await repo.last_audit() is None
    e0 = build_event(None, timestamp=T0, **kw)
    e1 = build_event(e0, timestamp=T0 + timedelta(seconds=1), **kw)
    e2 = build_event(e1, timestamp=T0 + timedelta(seconds=2), **kw)
    for e in (e0, e1, e2):
        await repo.append_audit(e)
    assert sorted(p for p in db.docs if p.startswith("audit/"))[0] == "audit/000000000000"
    with pytest.raises(ConflictError):
        await repo.append_audit(e1)  # seq already taken
    forged = e2.model_copy(update={"seq": 3, "prev_hash": "0" * 64})
    with pytest.raises(ConflictError):
        await repo.append_audit(forged)  # prev_hash does not match head
    assert await repo.last_audit() == e2
    assert await repo.list_audit(2) == [e1, e2]
    assert await repo.list_audit(0) == []


async def test_firestore_orders_vehicles_hazards_idempotency(
    repo_db: tuple[FirestoreRepository, FakeFirestore, Metrics],
) -> None:
    repo, _, _ = repo_db
    order = make_order()
    await repo.save_orders([order])
    assert await repo.get_order("O-1") == order
    assert await repo.get_order("O-2") is None
    [v, *_] = await repo.list_vehicles()
    moved = v.model_copy(update={"location": CTC})
    await repo.save_vehicles([moved])
    assert moved in await repo.list_vehicles()
    hz = [rect_hazard(BBSR, 4, 4, hid="hz-1")]
    await repo.save_hazards(hz)
    assert (await repo.load_state())[3] == hz
    assert await repo.get_idempotent("k") is None
    await repo.put_idempotent("k", "REQ-1")
    await repo.put_idempotent("k", "REQ-2")  # first writer wins
    assert await repo.get_idempotent("k") == "REQ-1"


async def test_firestore_counts_errors_for_corrupt_documents(
    repo_db: tuple[FirestoreRepository, FakeFirestore, Metrics],
) -> None:
    repo, db, metrics = repo_db
    db.docs[f"{DEPOTS}/D-BAD"] = {"id": "D-BAD"}
    with pytest.raises(ValueError, match="validation error"):
        await repo.list_depots()
    with pytest.raises(ValueError, match="validation error"):
        await repo.reserve_stock("O-1", "D-BAD", {SupplyItem.WATER: 1})
    assert metrics.get("firestore", Outcome.ERROR) == 2


@pytest.mark.skipif(
    not os.environ.get("FIRESTORE_EMULATOR_HOST"),
    reason="integration: needs the Firestore emulator (gcloud emulators firestore start)",
)
async def test_firestore_emulator_reserve_and_release() -> None:  # pragma: no cover - emulator only
    from google.cloud.firestore import AsyncClient  # noqa: PLC0415

    repo = FirestoreRepository(AsyncClient(project="demo-reliefswarm"), Metrics())
    await repo.seed_if_empty()
    oid = f"O-it-{random.getrandbits(32):08x}"
    assert await repo.reserve_stock(oid, "D-BBSR", {SupplyItem.WATER: 1}) is True
    assert await repo.reserve_stock(oid, "D-BBSR", {SupplyItem.WATER: 1}) is False
    await repo.release_stock(oid)


# --- Live wiring -----------------------------------------------------------------------------------


async def test_build_live_wires_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    monkeypatch.delenv("GOOGLE_GENAI_USE_ENTERPRISE", raising=False)
    rec = Recorder(httpx.Response(200))
    engine, deps, http = await build_live(
        live_settings(),
        firestore=FakeFirestore(),  # type: ignore[arg-type]
        transport=httpx.MockTransport(rec),
    )
    assert isinstance(deps.weather, OpenMeteoWeather)
    assert isinstance(deps.router, OrsRouter)
    assert isinstance(deps.repo, FirestoreRepository)
    assert deps.llm is not None
    assert engine.deps is deps
    assert deps.new_id("O") != deps.new_id("O")
    await http.aclose()
    with pytest.raises(ValueError, match="SIMULATION_MODE"):
        await build_live(Settings())
