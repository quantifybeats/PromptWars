# ARCHITECTURE

## Components

| Layer | Module | Responsibility |
|---|---|---|
| HTTP | `app/api.py` | Routes, strict body parsing, operator auth, error mapping, template rendering |
| HTTP | `app/security.py` | ASGI middleware: correlation ID, CSP nonce + security headers, body-size limit, POST rate limit, JSON access logs with redaction, generic 500s |
| Application | `app/agents/engine.py` | `SwarmEngine`: idempotent intake (single-flight per key), approve/reject, re-planning `tick` |
| Agents (ADK) | `app/agents/coordinator.py` | Builds the per-request `Workflow` graph and runs it; `commit_orders` applies the guardrail, reserves stock, audits |
| Agents (ADK) | `app/agents/gather.py`, `routing_agent.py` | Deterministic `BaseAgent`s: weather→hazards, fleet, inventory, safe routing |
| Agents (ADK) | `app/agents/llm.py` | `GuardedLlm`: call cap, timeout, retry+jitter, schema validation, template fallback; prompt builder |
| Domain tools | `app/tools/*` | Pure functions: geometry, hazards, safe-routing rule, OR-Tools allocation + CVRPTW, guardrail, audit chain |
| Services | `app/services/protocols.py` | `Protocol` per external dependency |
| Services | `app/services/mocks.py` | Simulation implementations (seeded cyclone, arc router, in-memory repo) |
| Services | `app/services/{open_meteo,ors,firestore_repo,gemini,http}.py` | Live adapters behind the same Protocols |
| Services | `app/services/{cache,ratelimit,metrics,audit_log,clock}.py` | TTL cache + single-flight, token buckets, call counters, serialised audit append, injected clocks |
| Composition | `app/wiring.py`, `app/services/live.py` | Build the dependency graph for simulation / live |

## Data flow (one relief request)

1. `POST /api/requests` → middleware (size, rate, headers) → strict `ReliefRequestIn.model_validate_json`.
2. `SwarmEngine.submit` → audit `REQUEST_RECEIVED` → `run_dispatch`.
3. ADK `Workflow`: gather agents run concurrently and fill a typed per-request `DispatchBoard`.
4. `plan_allocation`: hazard index built once (merged, buffered, `prepared`) → min-cost-flow allocation →
   loads split by truck capacity → CVRPTW in a worker thread (time-limited).
5. `RoutingAgent`: safe-routing rule per leg for every assigned truck, concurrently.
6. `commit_orders`: guardrail → stock reservation (transaction, idempotent by order id) → persist → audit.
7. Coordinator `LlmAgent`: one guarded Gemini call over the delimited plan; rationale audited.

Re-planning (`POST /api/simulate/tick` in simulation; live: a heartbeat at most every `MONITOR_INTERVAL_SECONDS`, triggered by `/api/state` polls or `POST /api/fleet/refresh`): expire stale pending orders → refresh hazards → move
trucks → for each EN_ROUTE truck test only its *remaining* path against the new index → re-route
(`REROUTED`) or hold + escalate (`HELD`). Unaffected trucks are not touched and no LLM call is made.

## Threat model (STRIDE-lite)

| Threat | Vector | Mitigation | Evidence |
|---|---|---|---|
| Spoofing | Unauthenticated approve/reject | `X-Operator-Token` (constant-time compare) required in live mode; demo-level control | `app/api.py` `require_operator`; `test_operator_token_enforced_when_configured` |
| Tampering | Edit/delete audit history | SHA-256 hash chain, append-only with seq/prev-hash check | `app/tools/audit.py`; `test_tampered_event_is_detected` |
| Tampering | Prompt injection via `notes` | Notes are never sent to the model; prompt holds only code-generated data in an escaped delimited block; empty tool allowlist; schema-validated, sanitised, display-only output | `app/agents/llm.py`; `test_injection_in_notes_cannot_change_decisions`, `test_prompt_escapes_delimiter_in_any_string_field` |
| Repudiation | Who approved what | Every decision audited with actor + reason + inputs hash | `engine.py` `_audit` |
| Info disclosure | Stack traces, echoed input, keys in logs | Generic 500 + correlation ID, validation detail = field+message only, `redact()` in JSON formatter, `SecretStr` | `test_500_is_generic_and_key_never_logged` |
| Info disclosure | SSRF via outbound calls | Fixed host allowlist (ORS, Open-Meteo, Gemini); no user-supplied URLs | `app/services/http.py` |
| DoS | Large/streamed bodies, floods | 16 KiB body cap incl. chunked, per-client token bucket on POST, bounded caches/LRUs, solver time limits | `test_oversized_streamed_payload_is_413`, `test_post_rate_limit_is_429` |
| DoS / cost | Quota exhaustion | ORS outbound token bucket, TTL caches + single-flight, 1 LLM call/request | `app/services/{ors,cache}.py` |
| Elevation | Container breakout impact | Non-root user, slim runtime image, least-privilege service account (`roles/datastore.user`) | `Dockerfile`, `deploy.sh` |
| XSS / clickjacking | Server data in UI | React text nodes only (no `dangerouslySetInnerHTML`), page config as an escaped JSON data block, nonce CSP without `unsafe-inline`, `frame-ancestors 'none'` | `web/src/`, `app/web.py`, `app/security.py` |

## Trade-offs

* **Workflow per request** instead of one long-lived agent tree: each run gets its own typed
  blackboard (no cross-request state leakage) at the cost of building a few Pydantic objects (~ms).
* **Blackboard + ADK events**: agents exchange typed Python objects through the board; ADK events
  carry only small summaries. Avoids JSON round-trips of geometry through session state.
* **Planning distances are haversine × road factor**: CVRPTW needs an n×n matrix; asking ORS for
  it would burn quota. Real road geometry is fetched only for the chosen legs.
* **Hazard cells vs ORS limits**: a 0.2° weather cell is ~460 km², above ORS's 200 km²
  `avoid_polygons` limit, so storms usually take the alternatives branch. A finer grid (0.1°) makes
  avoid-polygons usable at 4× the weather points (still one Open-Meteo call).
* **Rate limiting is per instance** (in-memory). With `--max-instances 2` the effective limit is 2×.
* **Template rationale in simulation**: offline mode never pretends to be Gemini (`rationale_source`).

## Verified APIs

Checked 2026-12-10 against official docs and installed package source. Numbers below are
what the code's config defaults are based on.

| Item | Verified fact | Source |
|---|---|---|
| google-adk 2.16.0 | `BaseAgent._run_async_impl(ctx)` for custom agents; `Workflow(edges=[(START, (a, b, c), JoinNode, next…)])` fans out concurrently (prototype measured 0.18 s for two 0.1 s nodes); `ParallelAgent` is **deprecated** in favour of `Workflow`; `RunConfig.max_llm_calls` caps LLM calls per run; custom models subclass `BaseLlm.generate_content_async(llm_request, stream)` | installed source `google/adk/{agents,workflow,models}` |
| google-genai 3.9.0 | client used by ADK's Gemini model | installed |
| OR-Tools 9.15 | `ortools.graph.python.min_cost_flow.SimpleMinCostFlow.solve_max_flow_with_min_cost`; routing still at `ortools.constraint_solver.pywrapcp` (`AddPickupAndDelivery`, `AddDimensionWithVehicleCapacity`, `AddDisjunction`); search params expose `time_limit` but no seed → we use deterministic `GREEDY_DESCENT` | installed source |
| shapely 2.2.0 | `shapely.transform`, `unary_union`, `prepared.prep` | installed |
| openrouteservice host | `api.openrouteservice.org` returns **410** (deprecated 2026-04-28, off since 2026-11-24). New: `https://api.heigit.org/openrouteservice/v2/directions/{profile}/geojson`; geocoding `https://api.heigit.org/pelias/v1/search` | ask.openrouteservice.org/t/…/7912 |
| ORS auth | raw key in `Authorization` header (no Bearer) | openrouteservice-py, live probe |
| ORS body | `coordinates` = `[[lng,lat],…]`; `options.avoid_polygons` = GeoJSON Polygon/MultiPolygon; `alternative_routes {target_count, weight_factor (1.4), share_factor (0.6)}`; response `features[].properties.summary.{distance m, duration s}` | ORS API reference + source |
| ORS restrictions | avoid_polygons area ≤ **200 km²**, extent ≤ **20 km**; route with avoid areas ≤ **150 km**; alternatives ≤ **100 km**, `target_count` ≤ **3**; 50 waypoints; 6 000 km max | giscience.github.io/openrouteservice/hosted-api-restrictions |
| ORS Standard quota | directions **2 000/day, 40/min** — only via search snippet (plans page is JS-only) → treated as unverified, config default 40/min | account.heigit.org/info/plans |
| Open-Meteo | `https://api.open-meteo.com/v1/forecast`; multi-location via comma lists → JSON **array**; `current=wind_gusts_10m,precipitation,weather_code` (km/h, mm, WMO); codes 75/86 heavy snow, 95/96/99 thunderstorm; free: < 600/min, 5 000/h, 10 000/day, 300 000/month; CC BY 4.0 "Weather data by Open-Meteo.com" | open-meteo.com/en/docs, /terms, /license |
| Gemini model | `gemini-2.5-flash` deprecated (routes to 3.5-flash-lite); recommended for new projects: `gemini-3.5-flash-lite` (free tier) → config default | aistudio.google.com/docs/models, /pricing |
| Gemini free tier | per-model RPM/RPD shown only inside AI Studio (not published); free-tier inputs may be used to improve products and read by human reviewers — "do not submit … personal information"; not for EEA/CH/UK end users | aistudio.google.com/docs/rate-limits, /terms |
| Firestore free | 1 GiB, **50 000 reads / 20 000 writes / 20 000 deletes per day**, one free DB per project | firebase.google.com/docs/firestore/quotas |
| Cloud Run free | 2 M requests/month, 180 000 vCPU-s, 360 000 GB-s (request-based billing); Google Cloud **Starter Tier**: no billing account, single region, covers Cloud Run + Firestore | docs.cloud.google.com/free/docs/free-cloud-features, /docs/starter-tier |
| Leaflet | 1.9.4 (last 1.x). SRI: js `sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=`, css `sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=` (re-hashed from unpkg, match) | leafletjs.com/install.html |
| OSM tiles | `https://tile.openstreetmap.org/{z}/{x}/{y}.png`; must send Referer; visible "© OpenStreetMap contributors" link to /copyright; no bulk prefetch | operations.osmfoundation.org/policies/tiles |
| google-cloud-firestore 2.34.2 | `AsyncClient(project, database=…)`; `async_transactional(fn)(tx)` retries only on `Aborted`, then raises `ValueError` chained from it; `AsyncDocumentReference.create()` raises `Conflict`/`AlreadyExists` if the doc exists (used for first-writer-wins idempotency + audit append); `AsyncClient.get_all` is an async generator with no order guarantee; reads must precede writes in a transaction | installed source `google/cloud/firestore_v1/async_*.py` |
| Firestore limits | 500 writes per batch; 1 MiB per document; no directly nested arrays (hazard rings stored as one JSON string) | Firestore docs |
| google-genai 3.9.0 (detail) | `HttpOptions.timeout` is in **milliseconds**; `HttpRetryOptions.attempts` counts the first try (1 = no retries; unset = 5); explicit `vertexai=False` ignores `GOOGLE_GENAI_USE_VERTEXAI` | installed `google/genai/{client,_api_client,types}.py` |
| ADK `Gemini` model | fields `model`, `client_kwargs` (excluded from repr), `retry_options`, `base_url`, `api_version`; client built lazily per event loop | installed `google/adk/models/google_llm.py` |
| httpx 0.29.0 | `MockTransport` accepts sync/async handlers (used for offline adapter tests); `TimeoutException` ⊂ `TransportError` | installed `httpx/_transports/mock.py` |
| Open-Meteo (detail) | several locations return a JSON **list** (one location: an object); each location is billed as one call; errors are HTTP 400 `{"error": true, "reason"}` | open-meteo.com/en/docs (via Context7) |
| ORS response | `POST /v2/directions/{profile}/geojson` → FeatureCollection, `properties.summary.{distance, duration}` (m, s); errors `{"error": {"message", "code"}}`; `instructions=false` shrinks payloads | openrouteservice API reference (via Context7) |
