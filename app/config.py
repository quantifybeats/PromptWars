"""Application settings, loaded only from environment variables (pydantic-settings).

Secrets (API keys, operator token) have NO default value other than ``None`` and are
required only when ``SIMULATION_MODE`` is false. Every URL, model ID and numeric
limit used by the logic lives here so nothing is hardcoded in the code paths.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _host(url: str) -> str:
    """Return the network location (host[:port]) of ``url``."""
    return urlsplit(url).netloc


def _is_explicit_origin(origin: str) -> bool:
    """An exact https origin, or http://localhost[:port] for local development."""
    parts = urlsplit(origin)
    if parts.path or parts.query or parts.fragment or parts.username:
        return False
    if parts.scheme == "https":
        return bool(parts.hostname) and "*" not in origin
    return parts.scheme == "http" and parts.hostname == "localhost"


class Settings(BaseSettings):
    """All runtime configuration. See ``.env.example`` for documentation."""

    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True)

    # --- Mode -------------------------------------------------------------------
    simulation_mode: bool = True
    seed: int = 7

    # --- Secrets (never defaulted, never logged) ---------------------------------
    google_api_key: SecretStr | None = None
    ors_api_key: SecretStr | None = None
    operator_token: SecretStr | None = None

    # --- Google services -----------------------------------------------------------
    gemini_model: str = "gemini-3.5-flash-lite"
    gcp_project: str | None = None
    firestore_database: str = "(default)"
    max_llm_calls_per_request: Annotated[int, Field(ge=1, le=3)] = 1
    llm_timeout_seconds: Annotated[float, Field(gt=0, le=60)] = 8.0
    llm_requests_per_minute: Annotated[int, Field(ge=1)] = 10  # global, across all clients
    llm_max_retries: Annotated[int, Field(ge=0, le=5)] = 2

    # --- External endpoints ----------------------------------------------------------
    ors_base_url: str = "https://api.heigit.org/openrouteservice"
    ors_profile: str = "driving-hgv"
    open_meteo_base_url: str = "https://api.open-meteo.com/v1/forecast"
    gemini_host: str = "generativelanguage.googleapis.com"
    map_tile_url: str = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    leaflet_cdn_base: str = "https://unpkg.com/leaflet@1.9.4/dist"
    leaflet_js_sri: str = "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo="
    leaflet_css_sri: str = "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY="
    http_timeout_seconds: Annotated[float, Field(gt=0, le=30)] = 10.0
    http_max_retries: Annotated[int, Field(ge=0, le=5)] = 3

    # --- openrouteservice restrictions (verified, see ARCHITECTURE.md > Verified APIs)
    ors_avoid_max_area_km2: float = 200.0
    ors_avoid_max_extent_km: float = 20.0
    ors_avoid_max_route_km: float = 150.0
    ors_alternatives_max_route_km: float = 100.0
    ors_alternatives_count: Annotated[int, Field(ge=1, le=3)] = 3
    ors_requests_per_minute: Annotated[int, Field(ge=1)] = 40

    # --- Weather hazard thresholds -----------------------------------------------------
    hazard_wind_gust_kmh: float = 75.0
    hazard_precipitation_mm: float = 10.0
    hazard_weather_codes: Annotated[tuple[int, ...], NoDecode] = (75, 86, 95, 96, 99)
    hazard_buffer_km: Annotated[float, Field(ge=0, le=50)] = 2.0
    hazard_ttl_minutes: Annotated[int, Field(ge=5, le=24 * 60)] = 60
    weather_grid_step_deg: Annotated[float, Field(gt=0.01, le=1.0)] = 0.2
    cache_ttl_seconds: Annotated[int, Field(ge=600)] = 1800
    cache_coord_decimals: Annotated[int, Field(ge=1, le=4)] = 2

    # --- Operating region (bbox) — default: coastal Odisha, India (cyclone-prone) -----
    region_min_lat: float = 19.2
    region_max_lat: float = 21.0
    region_min_lng: float = 84.6
    region_max_lng: float = 86.8

    # --- Dispatch guardrails & solvers -------------------------------------------------
    auto_approve_max_units: Annotated[int, Field(ge=0)] = 500
    solver_time_limit_seconds: Annotated[float, Field(gt=0, le=30)] = 2.0
    vehicle_speed_kmh: Annotated[float, Field(gt=5, le=120)] = 40.0
    road_factor: Annotated[float, Field(ge=1.0, le=3.0)] = 1.3
    sim_tick_minutes: Annotated[int, Field(ge=1, le=120)] = 10
    monitor_interval_seconds: Annotated[int, Field(ge=30)] = 300  # live re-plan heartbeat
    state_cache_seconds: Annotated[float, Field(ge=0, le=60)] = 5.0  # /api/state snapshot reuse
    # Opt-in: real Gemini rationale while everything else stays simulated (needs GOOGLE_API_KEY).
    simulation_use_gemini: bool = False

    # --- HTTP API security -----------------------------------------------------------------
    cors_allowed_origins: Annotated[tuple[str, ...], NoDecode] = ()
    max_body_bytes: Annotated[int, Field(ge=1024, le=1_048_576)] = 16_384
    rate_limit_per_minute: Annotated[int, Field(ge=1)] = 30
    rate_limit_burst: Annotated[int, Field(ge=1)] = 10
    read_rate_limit_per_minute: Annotated[int, Field(ge=1)] = 240
    auth_failures_per_minute: Annotated[int, Field(ge=1)] = 5
    max_concurrent_dispatches: Annotated[int, Field(ge=1, le=64)] = 8
    max_pending_orders: Annotated[int, Field(ge=1)] = 100
    pending_ttl_hours: Annotated[float, Field(gt=0, le=168)] = 24.0
    enable_hsts: bool = False
    """Use the right-most X-Forwarded-For hop (appended by Cloud Run's front end) as client IP."""
    log_level: str = "INFO"

    @model_validator(mode="before")
    @classmethod
    def _split_csv(cls, data: object) -> object:
        """Allow comma-separated env values for tuple settings."""
        if isinstance(data, dict):
            for key in ("hazard_weather_codes", "cors_allowed_origins"):
                raw = data.get(key)
                if isinstance(raw, str):
                    parts = [p.strip() for p in raw.split(",") if p.strip()]
                    data[key] = (
                        tuple(int(p) for p in parts) if key == "hazard_weather_codes" else tuple(parts)
                    )
        return data

    @model_validator(mode="after")
    def _require_live_secrets(self) -> Settings:
        """Live mode must have every secret; simulation mode needs none."""
        if self.region_min_lat >= self.region_max_lat or self.region_min_lng >= self.region_max_lng:
            raise ValueError("region bbox is empty")
        if not self.simulation_mode:
            missing = [
                name
                for name in (
                    "google_api_key",
                    "ors_api_key",
                    "operator_token",
                    "gcp_project",
                )
                if getattr(self, name) is None
            ]
            if missing:
                raise ValueError(f"live mode requires: {', '.join(missing).upper()}")
        if self.operator_token is not None and len(self.operator_token.get_secret_value()) < 32:
            raise ValueError("OPERATOR_TOKEN must be at least 32 characters")
        if not all(_is_explicit_origin(o) for o in self.cors_allowed_origins):
            raise ValueError("CORS_ALLOWED_ORIGINS must list explicit https origins (no '*' or 'null')")
        return self

    # --- Derived values (never hand-typed elsewhere) -----------------------------------------
    @property
    def tile_host(self) -> str:
        return _host(self.map_tile_url.replace("{s}.", ""))

    def secret_values(self) -> tuple[str, ...]:
        """Configured secret strings, so log redaction can mask them verbatim."""
        return tuple(
            v.get_secret_value()
            for v in (self.google_api_key, self.ors_api_key, self.operator_token)
            if v is not None and v.get_secret_value()
        )

    def in_region(self, lat: float, lng: float) -> bool:
        return (
            self.region_min_lat <= lat <= self.region_max_lat
            and self.region_min_lng <= lng <= self.region_max_lng
        )

    @property
    def leaflet_csp_source(self) -> str:
        """CSP source scoped to the pinned Leaflet directory (not the whole CDN host)."""
        return self.leaflet_cdn_base.rstrip("/") + "/"

    @property
    def outbound_host_allowlist(self) -> frozenset[str]:
        """Only hosts the backend may call (SSRF defence)."""
        return frozenset(
            {
                _host(self.ors_base_url),
                _host(self.open_meteo_base_url),
                self.gemini_host,
            }
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton (read once from the environment)."""
    return Settings()
