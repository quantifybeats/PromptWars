"""FastAPI application: routes, security middleware, lifespan wiring.

Run locally (simulation, no keys):  ``uv run uvicorn app.api:create_app --factory``
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.agents.deps import SwarmDeps
from app.agents.engine import (
    BusyError,
    IdempotencyConflictError,
    OrderNotFoundError,
    OrderStateError,
    SwarmEngine,
    TooManyPendingError,
)
from app.config import Settings, get_settings
from app.models import ReliefRequestIn
from app.security import SecurityMiddleware, client_ip, configure_logging, rate_key
from app.services.ratelimit import KeyedRateLimiter
from app.wiring import build_simulation

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"


def asset_version(directory: Path = STATIC_DIR) -> str:
    """Content hash of every frontend file, used as the static URL prefix.

    Any edit gives every asset a new URL at once, so browsers can cache them as immutable and
    never mix old and new ES modules (relative ``./dom.js`` imports resolve inside the prefix).
    """
    digest = hashlib.sha256()
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        digest.update(path.relative_to(directory).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:12]


_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_\-]{8,64}$")
OrderId = Annotated[str, PathParam(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")]
AUDIT_TAIL = 20
ORDERS_TAIL = 200


def _error(status: int, error: str, headers: dict[str, str] | None = None, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": error, **extra}, status_code=status, headers=headers)


def _validation_details(exc: ValidationError) -> list[dict[str, str]]:
    """Field + message only: never echo the submitted input back."""
    return [
        {"field": ".".join(str(p) for p in err["loc"]) or "body", "message": err["msg"]}
        for err in exc.errors()
    ]


def create_app(
    settings: Settings | None = None, *, engine: SwarmEngine | None = None, deps: SwarmDeps | None = None
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.secret_values())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        closer = None
        if getattr(app.state, "engine", None) is None:
            if settings.simulation_mode:
                llm = None
                if settings.simulation_use_gemini and settings.google_api_key is not None:
                    from app.services.gemini import build_gemini  # noqa: PLC0415

                    llm = build_gemini(settings)
                app.state.engine, app.state.deps = build_simulation(settings, llm=llm)
            else:  # pragma: no cover - needs real credentials; exercised by deploy smoke test
                # Imported lazily so simulation never loads Firestore/Gemini clients.
                from app.services.live import build_live  # noqa: PLC0415

                app.state.engine, app.state.deps, closer = await build_live(settings)
        yield
        if closer is not None:  # pragma: no cover
            await closer.aclose()

    app = FastAPI(
        title="ReliefSwarm",
        version="0.1.0",
        docs_url=None,  # Swagger UI loads third-party scripts our CSP forbids
        redoc_url=None,
        openapi_url="/openapi.json" if settings.simulation_mode else None,
        lifespan=lifespan,
    )
    app.state.engine, app.state.deps = engine, deps
    app.state.settings = settings
    templates = Jinja2Templates(directory=ROOT / "templates")
    static_base = f"/static/{asset_version()}"
    app.mount(static_base, StaticFiles(directory=STATIC_DIR), name="static")

    def get_engine(request: Request) -> SwarmEngine:
        eng: SwarmEngine = request.app.state.engine
        return eng

    auth_failures = KeyedRateLimiter(per_minute=settings.auth_failures_per_minute, burst=5)

    def require_operator(request: Request, token: str | None) -> None:
        expected = settings.operator_token
        if expected is None and settings.simulation_mode:
            return  # simulation demo with no operator secret: only simulated stock can move
        ok = (
            expected is not None
            and bool(token)
            # bytes compare: constant-time and safe for non-ASCII header values
            and secrets.compare_digest(
                (token or "").encode("utf-8", "surrogateescape"), expected.get_secret_value().encode()
            )
        )
        if not ok:
            key = rate_key(client_ip(request.scope))
            if not auth_failures.allow(key):
                raise HTTPException(status_code=429, detail="rate limited")
            raise HTTPException(status_code=401, detail="operator token required")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _error(
            exc.status_code, str(exc.detail).replace(" ", "_") if exc.status_code < 500 else "error"
        )

    @app.exception_handler(RequestValidationError)
    async def bad_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        detail = [
            {"field": ".".join(str(p) for p in e.get("loc", ())), "message": str(e.get("msg", "invalid"))}
            for e in exc.errors()
        ]
        return _error(422, "validation_error", detail=detail)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index(request: Request) -> HTMLResponse:
        s = settings
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "csp_nonce": request.scope["state"]["csp_nonce"],
                "static_base": static_base,
                "tile_url": s.map_tile_url,
                "leaflet_css_url": f"{s.leaflet_cdn_base}/leaflet.css",
                "leaflet_js_url": f"{s.leaflet_cdn_base}/leaflet.js",
                "leaflet_css_sri": s.leaflet_css_sri,
                "leaflet_js_sri": s.leaflet_js_sri,
                "simulation_mode": s.simulation_mode,
                "region_bounds": [[s.region_min_lat, s.region_min_lng], [s.region_max_lat, s.region_max_lng]],
                "operator_token_required": not (s.simulation_mode and s.operator_token is None),
            },
        )

    cache: dict[str, Any] = {"version": 0, "built": -1.0, "built_version": -1, "body": b"", "etag": ""}

    def changed() -> None:
        cache["version"] += 1

    async def snapshot(eng: SwarmEngine) -> tuple[bytes, str]:
        """Serialised dashboard state, reused for ``STATE_CACHE_SECONDS`` unless something changed,
        so many open tabs cost one repository read per window, not one per poll."""
        if await eng.maybe_monitor() is not None:
            changed()
        fresh = monotonic() - cache["built"] < settings.state_cache_seconds
        if fresh and cache["built_version"] == cache["version"]:
            return cache["body"], cache["etag"]
        version = cache["version"]
        state = await eng.deps.repo.load_state(orders_limit=ORDERS_TAIL)
        audit = await eng.deps.repo.list_audit(AUDIT_TAIL)
        orders = sorted(state.orders, key=lambda o: o.created_at, reverse=True)
        body = {
            "now": eng.deps.clock.now().isoformat(),
            "simulation_mode": settings.simulation_mode,
            "hazards": [h.model_dump(mode="json") for h in state.hazards],
            "vehicles": [v.model_dump(mode="json") for v in state.vehicles],
            "depots": [d.model_dump(mode="json") for d in state.depots],
            "orders": [o.model_dump(mode="json") for o in orders],
            "audit": [
                e.model_dump(mode="json", exclude={"inputs_hash", "prev_hash"}) for e in reversed(audit)
            ],
        }
        raw = json.dumps(body, separators=(",", ":")).encode()
        etag = '"' + hashlib.sha256(raw).hexdigest()[:20] + '"'
        cache.update(built=monotonic(), built_version=version, body=raw, etag=etag)
        return raw, etag

    @app.get("/api/state")
    async def state(request: Request) -> Response:
        """Everything the UI needs; ``ETag``/``If-None-Match`` makes unchanged polls ~0 bytes."""
        raw, etag = await snapshot(get_engine(request))
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return Response(raw, media_type="application/json", headers={"ETag": etag})

    @app.post("/api/fleet/refresh")
    async def refresh(
        request: Request, x_operator_token: Annotated[str | None, Header(max_length=256)] = None
    ) -> dict[str, Any]:
        """Force one monitoring step now (live: elapsed-time dead reckoning + hazard re-plan)."""
        require_operator(request, x_operator_token)
        report = await get_engine(request).tick()
        changed()
        return dataclasses.asdict(report)

    @app.post("/api/requests")
    async def submit(
        request: Request, idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None
    ) -> JSONResponse:
        """Submit a relief request (``ReliefRequestIn``); strict JSON, unknown fields -> 422."""
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return _error(415, "unsupported_media_type")
        if idempotency_key is not None and not _IDEMPOTENCY_KEY.fullmatch(idempotency_key):
            return _error(
                422, "validation_error", detail=[{"field": "Idempotency-Key", "message": "invalid"}]
            )
        try:
            body = ReliefRequestIn.model_validate_json(await request.body())
        except ValidationError as exc:
            return _error(422, "validation_error", detail=_validation_details(exc))
        if not settings.in_region(body.location.lat, body.location.lng):
            detail = [{"field": "location", "message": "outside the operating region"}]
            return _error(422, "validation_error", detail=detail)
        try:
            result = await get_engine(request).submit(body, idempotency_key)
        except BusyError:
            return _error(503, "busy", headers={"Retry-After": "5"})
        except TooManyPendingError:
            return _error(429, "too_many_pending", headers={"Retry-After": "60"})
        except IdempotencyConflictError:
            # Generic on purpose: never disclose another submission's request id.
            return _error(409, "idempotency_conflict")
        changed()
        return JSONResponse(result.model_dump(mode="json"))

    async def decide(request: Request, order_id: str, token: str | None, approve: bool) -> JSONResponse:
        require_operator(request, token)
        eng = get_engine(request)
        try:
            order = await (eng.approve if approve else eng.reject)(order_id, actor="operator")
            changed()
        except OrderNotFoundError:
            return _error(404, "not_found")
        except OrderStateError as exc:
            return _error(409, "conflict", message=str(exc))
        return JSONResponse(order.model_dump(mode="json"))

    @app.post("/api/orders/{order_id}/approve")
    async def approve(
        request: Request,
        order_id: OrderId,
        x_operator_token: Annotated[str | None, Header(max_length=256)] = None,
    ) -> JSONResponse:
        return await decide(request, order_id, x_operator_token, approve=True)

    @app.post("/api/orders/{order_id}/reject")
    async def reject(
        request: Request,
        order_id: OrderId,
        x_operator_token: Annotated[str | None, Header(max_length=256)] = None,
    ) -> JSONResponse:
        return await decide(request, order_id, x_operator_token, approve=False)

    @app.post("/api/simulate/tick")
    async def tick(
        request: Request, x_operator_token: Annotated[str | None, Header(max_length=256)] = None
    ) -> dict[str, Any]:
        if not settings.simulation_mode:
            raise HTTPException(status_code=404, detail="not found")
        require_operator(request, x_operator_token)
        report = await get_engine(request).tick()
        changed()
        return dataclasses.asdict(report)

    @app.get("/api/metrics")
    async def metrics(request: Request) -> dict[str, Any]:
        """External-call counters by service and outcome. Counts only: no keys, no PII."""
        return {
            "external_calls": get_engine(request).deps.metrics.snapshot(),
            "llm_calls_cap_per_request": settings.max_llm_calls_per_request,
        }

    if settings.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_allowed_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "Idempotency-Key", "X-Operator-Token"],
            max_age=600,
        )
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(SecurityMiddleware, settings=settings)
    return app
