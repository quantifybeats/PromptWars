# CLAUDE.md — ReliefSwarm build rules (re-read at the start of each phase)

## Non-negotiable principles
1. LLM decides nothing numeric. Gemini only orchestrates + explains; allocation, routing, hazard checks, approval thresholds are pure typed tested Python.
2. Every external dependency has a mock behind a `Protocol`. `SIMULATION_MODE=true` (default) = full demo + core tests with zero keys, zero network.
3. No secrets in repo. Env vars only; `.env.example` placeholders; `.env` ignored; `config.py` has no secret defaults; gitleaks pre-commit.
4. Zero cost: free-tier / keyless services only, no credit card.
5. Lean repo: no unused deps, no build artifacts, lockfile yes, < 1 MB, single `main` branch.
6. Model IDs, endpoints, URLs come from config — never literals in logic.
7. Determinism: inject `Clock` + seeded `random.Random`; no `datetime.now()` in core logic.

## External services
Google: Gemini (AI Studio free key `GOOGLE_API_KEY`, 1 call/request, no PII), ADK (AI Studio, not Vertex),
OR-Tools (allocation + CVRPTW, time-limited, seeded), Firestore (free quota, transactions, batched reads),
Cloud Run (Dockerfile + deploy.sh, JSON logs to stdout).
Non-Google: openrouteservice (key in header, token bucket), Open-Meteo (no key, cache >=10 min),
Leaflet + OSM tiles (pinned CDN + SRI).

## Safe-routing rule (app/tools/routing.py) — limits from config, verified vs ORS restrictions
1. All hazards <= 200 km2 AND <= 20 km extent AND trip <= 150 km -> ORS `avoid_polygons` (buffered union) + shapely safety net.
2. Else -> up to 3 alternatives (trip <= 100 km, else 1), shapely-filter vs ALL active hazards, rank by duration.
3. No safe route -> `NO_SAFE_ROUTE` + order `PENDING_HUMAN_APPROVAL`. Never fabricate a route.
Area/extent via local equirectangular projection at region centroid. Expired hazards ignored via injected clock.

## Cost & quota guardrails
- SIMULATION_MODE never calls external APIs.
- Live: TTL cache (>=10 min, rounded coords) + single-flight; re-route only when hazard hits an active route.
- Gemini: 1 coordinator call per request (`MAX_LLM_CALLS_PER_REQUEST`), backoff+jitter, timeout, template fallback.
- Count every external call (service x hit/miss/error) at `GET /api/metrics`.

## Build order gates (do not pass a failing gate)
1 models/config/protocols/mocks/tools + unit tests -> pytest green offline, ruff + mypy clean
2 ADK agents + fake Gemini -> integration + scenario tests pass, LLM calls <= cap
3 FastAPI + security + metrics + security review -> all green, findings fixed/justified
4 accessible frontend + axe -> 0 serious/critical, keyboard flow passes
5 real adapters (docs checked first) -> offline suite green, fixture tests
6 Docker/deploy/CI/pre-commit/README/ARCHITECTURE -> docker build ok, gitleaks clean
7 hostile-judge audit per criterion -> fixed, dead code removed, coverage + size reported
Never run gcloud deploy / create cloud resources. One conventional commit per gate.
