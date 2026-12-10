"""Models, config, hazard extraction and the audit hash chain."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from pydantic import ValidationError
from shapely import Polygon

from app.config import Settings
from app.models import LatLng, ReliefRequestIn, Severity, WeatherSample
from app.tools.audit import GENESIS_HASH, build_event, verify_chain
from app.tools.geo import haversine_km, path_length_km
from app.tools.hazards import HazardThresholds, active_hazards, classify, grid_points, samples_to_hazards
from tests.conftest import ORIGIN, PROJ, T0, rect_hazard

VALID = {"location": {"lat": 20.3, "lng": 85.8}, "items": {"WATER": 10}, "notes": "family of 4"}


def parse(body: dict[str, object]) -> ReliefRequestIn:
    return ReliefRequestIn.model_validate_json(json.dumps(body))


# --- models ------------------------------------------------------------------------------------


def test_valid_request_parses() -> None:
    req = parse(VALID)
    assert req.deadline_hours == 12
    assert req.location == LatLng(lat=20.3, lng=85.8)


@pytest.mark.parametrize(
    "patch",
    [
        {"location": {"lat": 91, "lng": 0}},
        {"location": {"lat": 0, "lng": -181}},
        {"items": {"WATER": 0}},
        {"items": {"WATER": 10_001}},
        {"items": {}},
        {"items": {"PLUTONIUM": 1}},
        {"notes": "x" * 501},
        {"deadline_hours": "5"},  # strict: no str -> int coercion
        {"deadline_hours": 0},
        {"priority": "URGENT!!"},
        {"surprise": True},  # extra="forbid"
    ],
)
def test_invalid_requests_are_rejected(patch: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        parse({**VALID, **patch})


def test_notes_control_characters_are_stripped() -> None:
    assert parse({**VALID, "notes": "ok\x00\x1b[31m\nline"}).notes == "ok[31m\nline"


def test_models_are_frozen() -> None:
    req = parse(VALID)
    with pytest.raises(ValidationError):
        req.notes = "changed"  # type: ignore[misc]


# --- config -------------------------------------------------------------------------------------


def test_simulation_mode_needs_no_secrets() -> None:
    s = Settings()
    assert s.simulation_mode
    assert s.google_api_key is None


def test_live_mode_requires_every_secret() -> None:
    with pytest.raises(ValidationError, match="GOOGLE_API_KEY"):
        Settings(simulation_mode=False)


def test_csv_env_values_and_derived_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://a.example, https://b.example")
    monkeypatch.setenv("HAZARD_WEATHER_CODES", "95,99")
    s = Settings()
    assert s.cors_allowed_origins == ("https://a.example", "https://b.example")
    assert s.hazard_weather_codes == (95, 99)
    assert s.tile_host == "tile.openstreetmap.org"
    assert s.leaflet_csp_source == "https://unpkg.com/leaflet@1.9.4/dist/"
    assert "api.open-meteo.com" in s.outbound_host_allowlist


def test_secret_never_appears_in_repr() -> None:
    s = Settings(ors_api_key="sk-test-123")  # type: ignore[arg-type]
    assert "sk-test-123" not in repr(s)


def test_empty_region_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(region_min_lat=21, region_max_lat=20)


# --- geo + hazards -------------------------------------------------------------------------------

TH = HazardThresholds(wind_gust_kmh=75, precipitation_mm=10, weather_codes=frozenset({95, 75}))


def sample(lat: float, lng: float, gust: float = 0, rain: float = 0, code: int = 0) -> WeatherSample:
    return WeatherSample(
        location=LatLng(lat=lat, lng=lng), wind_gusts_kmh=gust, precipitation_mm=rain, weather_code=code
    )


def test_haversine_and_projection_agree() -> None:
    b = LatLng(lat=20.0, lng=86.0)
    assert haversine_km(ORIGIN, b) == pytest.approx(52.3, abs=0.2)
    assert path_length_km([ORIGIN, b, ORIGIN]) == pytest.approx(2 * haversine_km(ORIGIN, b))
    rect = Polygon(rect_hazard(ORIGIN, 10, 4).ring)
    assert PROJ.area_km2(rect) == pytest.approx(40, rel=1e-6)
    assert PROJ.extent_km(rect) == pytest.approx(10, rel=1e-6)


def test_grid_points_cover_bbox() -> None:
    pts = grid_points(19.0, 20.0, 85.0, 86.0, 0.5)
    assert len(pts) == 4
    assert pts[0] == LatLng(lat=19.25, lng=85.25)


@pytest.mark.parametrize(
    ("s", "severity"),
    [
        (sample(20, 85, gust=74.9), None),
        (sample(20, 85, gust=75), Severity.MODERATE),
        (sample(20, 85, gust=80, rain=12), Severity.SEVERE),
        (sample(20, 85, gust=80, rain=12, code=95), Severity.EXTREME),
        (sample(20, 85, code=75), Severity.MODERATE),
    ],
)
def test_classify_thresholds(s: WeatherSample, severity: Severity | None) -> None:
    hit = classify(s, TH)
    assert (hit[0] if hit else None) is severity


def test_adjacent_cells_merge_into_one_polygon_with_worst_severity() -> None:
    samples = [
        sample(20.0, 85.0, gust=80),
        sample(20.0, 85.2, gust=80, rain=20, code=95),
        sample(20.0, 85.8, rain=11),  # separate cell
        sample(21.0, 86.0),  # calm
    ]
    zones = samples_to_hazards(samples, step_deg=0.2, thresholds=TH, now=T0, ttl=timedelta(minutes=60))
    assert len(zones) == 2
    merged = next(z for z in zones if z.severity is Severity.EXTREME)
    assert "WMO code 95" in merged.reason
    assert all(z.expires_at == T0 + timedelta(minutes=60) for z in zones)
    assert active_hazards(zones, T0 + timedelta(minutes=61)) == []


def test_calm_weather_produces_no_hazards() -> None:
    assert (
        samples_to_hazards([sample(20, 85)], step_deg=0.2, thresholds=TH, now=T0, ttl=timedelta(hours=1))
        == []
    )


# --- audit chain ----------------------------------------------------------------------------------


def chain(n: int):  # type: ignore[no-untyped-def]
    events = []
    prev = None
    for i in range(n):
        prev = build_event(
            prev,
            timestamp=T0 + timedelta(seconds=i),
            actor="test",
            action="DISPATCH",
            entity_id=f"o{i}",
            inputs={"i": i},
            outcome="OK",
            reason="r",
        )
        events.append(prev)
    return events


def test_chain_links_and_verifies() -> None:
    events = chain(5)
    assert events[0].prev_hash == GENESIS_HASH
    assert all(events[i].prev_hash == events[i - 1].hash for i in range(1, 5))
    assert verify_chain(events) is None


def test_tampered_event_is_detected() -> None:
    events = chain(4)
    events[2] = events[2].model_copy(update={"outcome": "REJECTED"})
    assert verify_chain(events) == 2


def test_deleted_event_is_detected() -> None:
    events = chain(4)
    del events[1]
    assert verify_chain(events) == 1


def test_inputs_hash_is_order_independent() -> None:
    a = build_event(
        None,
        timestamp=T0,
        actor="a",
        action="x",
        entity_id="e",
        inputs={"a": 1, "b": 2},
        outcome="o",
        reason="",
    )
    b = build_event(
        None,
        timestamp=T0,
        actor="a",
        action="x",
        entity_id="e",
        inputs={"b": 2, "a": 1},
        outcome="o",
        reason="",
    )
    assert a.hash == b.hash
