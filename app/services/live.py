"""Composition root for LIVE mode: real clock, Open-Meteo, openrouteservice, Firestore, Gemini.

Mirrors ``app.wiring.build_simulation``. Seeding an empty database is left to the caller:
``FirestoreRepository.seed_if_empty()`` on ``deps.repo``.
"""

from __future__ import annotations

import random

import httpx
from google.cloud.firestore import AsyncClient

from app.agents.deps import SwarmDeps
from app.agents.engine import SwarmEngine
from app.config import Settings
from app.services.audit_log import AuditLog
from app.services.clock import SystemClock
from app.services.firestore_repo import FirestoreRepository
from app.services.gemini import build_gemini
from app.services.http import OutboundHttp
from app.services.metrics import Metrics
from app.services.open_meteo import OpenMeteoWeather
from app.services.ors import OrsRouter


async def build_live(
    settings: Settings,
    *,
    firestore: AsyncClient | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[SwarmEngine, SwarmDeps, OutboundHttp]:
    """Wire the live adapters. The returned ``OutboundHttp`` must be ``aclose()``-d on shutdown.

    ``firestore`` and ``transport`` exist for tests; production uses Application Default
    Credentials and the real network.
    """
    if settings.simulation_mode:
        raise ValueError("build_live requires SIMULATION_MODE=false")
    clock = SystemClock()
    metrics = Metrics()
    http = OutboundHttp(settings, metrics, rng=random.Random(settings.seed), transport=transport)  # noqa: S311 - jitter only
    client = firestore or AsyncClient(project=settings.gcp_project, database=settings.firestore_database)
    repo = FirestoreRepository(client, metrics)
    deps = SwarmDeps(
        settings=settings,
        clock=clock,
        # IDs are persisted across restarts and instances: a fixed seed would replay the same IDs
        # and collide with stored orders/reservations, so live mode draws them from the OS CSPRNG.
        rng=random.SystemRandom(),
        weather=OpenMeteoWeather(settings, http, metrics),
        router=OrsRouter(settings, http, metrics),
        repo=repo,
        metrics=metrics,
        audit=AuditLog(repo, clock),
        llm=build_gemini(settings),
    )
    await repo.seed_if_empty()  # first deploy: demo depots + fleet; no-op afterwards
    return SwarmEngine(deps), deps, http
