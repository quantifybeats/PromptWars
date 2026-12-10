# ReliefSwarm — autonomous emergency-response & supply-logistics swarm

**ReliefSwarm** coordinates essential supply distribution during disasters with a network of
specialised **Google ADK** agents — deterministic agents that do the deciding, plus one LLM agent
that explains (see *Deviations* for why the LLM decides nothing numeric). The **WeatherHazardAgent** *monitors weather*
(Open-Meteo grid → hazard polygons), the **FleetAgent** tracks *vehicle locations*, the
**InventoryAgent** *identifies available supplies* per depot, the **RoutingAgent** *determines
safe delivery routes* (openrouteservice + a shapely safety net), and the **DispatchCoordinator**
*autonomously coordinates relief orders*: **Google OR-Tools** allocates stock (min-cost flow)
and assigns trucks (CVRPTW), a deterministic **guardrail** decides what may dispatch without a
human, and **one Gemini call** explains the decision. A monitoring heartbeat (live: at most every
`MONITOR_INTERVAL_SECONDS`, driven by dashboard polls or `POST /api/fleet/refresh`; simulation:
**Advance simulation**) refreshes weather, advances trucks, expires stale pending orders and
re-routes only the trucks whose remaining path is crossed by a new hazard — or holds them and asks
a human. Every response carries the ADK `agent_trace` (which agent did what).
Every decision lands in a **hash-chained audit log**. The whole demo runs offline with zero keys.

> Demo region: coastal Odisha, India (cyclone-prone). Stock levels and fleet are synthetic.

## Google services

| Google service | What it does here | Where |
|---|---|---|
| **Google ADK** (`google-adk` 2.16) | Per-request `Workflow` graph: three custom deterministic `BaseAgent`s fan out in parallel → `JoinNode` → planning tool → `RoutingAgent` → `commit_orders` → coordinator `LlmAgent`; `RunConfig.max_llm_calls` caps LLM calls | [app/agents/coordinator.py](app/agents/coordinator.py), [gather.py](app/agents/gather.py), [routing_agent.py](app/agents/routing_agent.py) |
| **Gemini** (AI Studio free tier, `GEMINI_MODEL`) | Exactly one call per relief request: plain-language rationale for the operator. Never decides numbers | [app/agents/llm.py](app/agents/llm.py), [app/services/gemini.py](app/services/gemini.py) |
| **Google OR-Tools** | `SimpleMinCostFlow.solve_max_flow_with_min_cost` allocation; pickup-and-delivery CVRPTW with capacities, deadlines and drop penalties | [app/tools/allocation.py](app/tools/allocation.py), [app/tools/vrp.py](app/tools/vrp.py) |
| **Firestore** (free quota) | Inventory, fleet, orders, hazards, idempotency keys, append-only audit; stock reservation in a transaction | [app/services/firestore_repo.py](app/services/firestore_repo.py) |
| **Cloud Run** (Starter Tier friendly) | Container deploy; JSON logs on stdout → Cloud Logging | [Dockerfile](Dockerfile), [deploy.sh](deploy.sh) |

Non-Google services (same `Protocol` interfaces, each with an offline mock):

| Service | Why | Where |
|---|---|---|
| openrouteservice (free Standard plan) | Truck routing with `avoid_polygons` / alternatives; keyless alternatives don't exist at this quality | [app/services/ors.py](app/services/ors.py) |
| Open-Meteo (no key) | Free, keyless, multi-location current weather | [app/services/open_meteo.py](app/services/open_meteo.py) |
| Leaflet + OpenStreetMap tiles | Free map; Leaflet pinned with SRI, injected per request with the CSP nonce | [app/web.py](app/web.py) |

## Scoring criteria → evidence

| Criterion | Evidence (run it yourself) |
|---|---|
| **Code quality** | `ruff` (strict rule set) + `mypy --strict` clean; pure domain logic in `app/tools/` separated from I/O behind `Protocol`s ([protocols.py](app/services/protocols.py)); frozen, `extra="forbid"` Pydantic models ([models.py](app/models.py)); config-only model IDs/URLs ([config.py](app/config.py)) |
| **Security** | Nonce CSP without `unsafe-inline`, CDN scoped to the pinned Leaflet path + SRI; body cap incl. chunked; per-client (IPv6 /64) token buckets on reads, writes and failed operator auth; strict JSON + region check; constant-time byte compare of a ≥32-char operator token; generic 500 + correlation ID; log redaction of configured secrets; prompt-injection containment; hash-chained audit; non-root container. Tests: [test_api.py](tests/test_api.py). Threat model: [ARCHITECTURE.md](ARCHITECTURE.md#threat-model-stride-lite) |
| **Efficiency** | One Gemini call per request (0 in simulation); TTL caches + single-flight for Open-Meteo/ORS; ORS outbound token bucket; hazard index merged/buffered/prepared once per request; OR-Tools in a worker thread with time limits; re-routing only for trucks whose *remaining* path is hit; UI polls only while visible. Counters: `GET /api/metrics` |
| **Testing** | 223 offline tests + 29 browser a11y tests (16 console, 13 landing); 97 % branch coverage on `app/tools`, `app/agents`, `app/models.py` (gate: 85 %); scenario tests for storm → re-route / hold → approve; Gemini 429/503/timeout/garbage fallbacks; adapter tests against recorded fixtures via `httpx.MockTransport` |
| **Accessibility** | WCAG 2.2 AA on both pages (overview `/`, console `/console`): landmarks, skip links, labelled form with linked errors + focused error summary, polite/assertive live regions, keyboard-operable map with a table alternative, symbol+text status, dark default + light theme both ≥ 4.5:1, 320 px reflow, reduced motion honoured by every animation (`MotionConfig reducedMotion="user"`, canvas loops stop). `pytest -m a11y`: axe 0 serious/critical in dark and light at 1280 and 320 px, a keyboard-only submit → approve flow, focus rescue, and no running animation under reduced motion |
| **Alignment** | Each problem-statement verb maps to running code in a named ADK agent (first paragraph), visible per request in `agent_trace`; live monitoring heartbeat re-plans without a request; safe-routing rule and human-approval guardrail are explicit, tested code paths |
| **Google services** | ADK `Workflow` + `LlmAgent`, Gemini, OR-Tools (two solvers), Firestore transactions, Cloud Run — see table above |

## How it works

```mermaid
flowchart LR
  U[Operator / field team] -->|POST /api/requests| API[FastAPI + SecurityMiddleware]
  API --> ENG[SwarmEngine]
  ENG --> WF{{ADK Workflow: dispatch_workflow}}
  subgraph Parallel gather
    W[WeatherHazardAgent] --- F[FleetAgent] --- I[InventoryAgent]
  end
  WF --> W & F & I
  W & F & I --> J[gather_join]
  J --> P[plan_allocation<br/>OR-Tools min-cost flow + CVRPTW]
  P --> R[RoutingAgent<br/>safe-routing rule]
  R --> C[commit_orders<br/>guardrail · stock txn · audit]
  C --> L[dispatch_coordinator LlmAgent<br/>1 guarded Gemini call]
  W -.-> OM[(Open-Meteo)]
  R -.-> ORS[(openrouteservice)]
  C -.-> FS[(Firestore)]
  L -.-> GM[(Gemini)]
```

```mermaid
sequenceDiagram
  participant Op as Operator UI
  participant API
  participant WF as ADK Workflow
  participant DB as Repository
  participant G as Gemini
  Op->>API: POST /api/requests (Idempotency-Key)
  API->>API: size limit · rate limit · strict validation
  API->>WF: run_dispatch(request)
  par gather
    WF->>DB: weather → hazards
    WF->>DB: list vehicles
    WF->>DB: list depots
  end
  WF->>WF: allocate (min-cost flow) → loads → CVRPTW
  WF->>WF: safe route per truck (ORS + shapely)
  WF->>DB: guardrail → reserve stock (txn) → save orders → audit
  WF->>G: 1 call, plan as delimited data (timeout, retry, schema)
  G-->>WF: {"summary": …} or template fallback
  WF-->>Op: orders + rationale (aria-live announcement)
```

```mermaid
flowchart TD
  S[Trip + active hazards] --> A{All buffered hazards ≤ 200 km² and ≤ 20 km<br/>and trip ≤ 150 km?}
  A -- yes --> B[ORS directions with options.avoid_polygons]
  A -- no --> C{trip ≤ 100 km?}
  C -- yes --> D[ORS: up to 3 alternatives]
  C -- no --> E[ORS: single route]
  B --> N[shapely safety net vs ALL active hazards + buffer]
  D --> N
  E --> N
  N --> K{any safe?}
  K -- yes --> O[fastest safe route]
  K -- no --> X[NO_SAFE_ROUTE → PENDING_HUMAN_APPROVAL<br/>never fabricate a route]
```

## Run it

Simulation mode (default): no keys, no network, deterministic.

```bash
uv sync
```

Build the web pages once (Node 22; the container image does this in its own stage):

```bash
cd web && npm ci && npm run build && cd ..
```

```bash
uv run uvicorn app.api:create_app --factory --port 8080
```

Open http://localhost:8080 for the overview and http://localhost:8080/console for the operator
console: submit a request, press **Advance simulation**, approve held orders. Without the build
the API still runs and the pages show a short "not built" notice.

On Vercel (FastAPI preset, `app/main.py`) the same build runs from `[tool.vercel.scripts]` in
[pyproject.toml](pyproject.toml).

Working on the frontend: keep the API running on port 8000 and start Vite, which proxies `/api`
and fills the page head from `GET /api/config` exactly as the server does:

```bash
cd web && npm run dev
```

Tests (offline):

```bash
uv run pytest --cov=app/tools --cov=app/agents --cov=app.models
```

Accessibility tests (need a browser, run in CI job `a11y`):

```bash
uv run playwright install chromium && uv run pytest -m a11y
```

Deploy to Cloud Run (you run it; it reads secrets from your shell, never from the repo):

```bash
GCP_PROJECT=my-project GOOGLE_API_KEY=… ORS_API_KEY=… OPERATOR_TOKEN=… ./deploy.sh
```

## Safety & autonomy

* **LLM decides nothing numeric.** Allocation, vehicle choice, routes, hazard checks and approval
  status are pure, typed, tested functions. Gemini receives the *already committed* plan.
* **Guardrail** ([app/tools/guardrail.py](app/tools/guardrail.py)): auto-dispatch only if a safe
  route exists, a vehicle is assigned, the request's allocated units ≤ `AUTO_APPROVE_MAX_UNITS`
  (whole request, so splitting across trucks cannot bypass it) and the route keeps
  > `HAZARD_BUFFER_KM` from every hazard. Everything else → `PENDING_HUMAN_APPROVAL`.
* **Human approval re-checks safety**: approving a held order re-plans against freshly sampled weather (cached), not stored zones; a
  human can waive thresholds, never safety (`APPROVE_BLOCKED` is audited).
* **Audit**: every event stores SHA-256 of the previous one ([app/tools/audit.py](app/tools/audit.py));
  `verify_chain` pinpoints the first tampered/deleted event.
* **Failure behaviour**: Gemini down/slow/garbage → template rationale, dispatch unaffected.
  Routing provider down → `NO_SAFE_ROUTE` → human. Stock race → order held, never oversold.
* **Prompt injection / PII**: requester free text (`notes`) is **never sent to Gemini** — the prompt is
  built only from decided, code-generated data inside an escaped `<dispatch_data>` block. The
  coordinator also has an empty tool allowlist, replies must validate against `Rationale`, are
  stripped of links/markup and only ever displayed.
* **Abuse limits**: pending orders expire after `PENDING_TTL_HOURS` (stock released), a global
  `MAX_PENDING_ORDERS` cap, `MAX_CONCURRENT_DISPATCHES` (503 when full), and a global
  `LLM_REQUESTS_PER_MINUTE` budget for Gemini.

## Cost & quota

Everything defaults to **zero cost**: simulation mode makes no external call at all.

| Service | Free allowance (verified, see ARCHITECTURE › Verified APIs) | How this app stays inside it |
|---|---|---|
| Gemini (AI Studio key) | free tier, rate-limited | exactly 1 call per relief request (`MAX_LLM_CALLS_PER_REQUEST`, also enforced by ADK `RunConfig.max_llm_calls`); one overall timeout; template fallback; no re-plan ever calls the LLM |
| openrouteservice | Standard plan (2000 directions/day, 40/min — *not re-verified*) | outbound token bucket at `ORS_REQUESTS_PER_MINUTE`; 30-min TTL cache on rounded coordinates + single-flight; only chosen legs are routed (planning uses haversine × road factor) |
| Open-Meteo | < 10,000 calls/day (each location counts) | ~120 grid points per refresh × cache TTL 30 min ⇒ ≤ ~5,800/day worst case |
| Firestore | 50k reads / 20k writes per day | `/api/state` is one cached snapshot per `STATE_CACHE_SECONDS` window (shared by all tabs, invalidated on writes, `ETag`/304), reading only the newest 200 orders; writes only on decisions |
| Cloud Run | 2M requests/month | scale to zero, `--max-instances 1` default |

Watch real usage at `GET /api/metrics` (service × ok/hit/miss/error/fallback).

## Attribution & licences

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL) ·
[Weather data by Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0) ·
Routing by [openrouteservice](https://openrouteservice.org/) (HeiGIT) ·
[Leaflet](https://leafletjs.com/) (BSD-2-Clause) ·
motion components adapted from [amicro](https://github.com/Subhan-code/Amicro--Micro-transitions-)
(MIT, licence in [web/src/components/amicro/LICENSE](web/src/components/amicro/LICENSE)) ·
[Geist](https://vercel.com/font) fonts (OFL), bundled locally.

## Deviations from spec

| Spec said | We did | Why |
|---|---|---|
| Coordinator `LlmAgent` orchestrates tool calls | ADK `Workflow` graph makes the (deterministic) tool sequence; the single `LlmAgent` only explains | With a cap of 1 LLM call per request, an LLM tool-calling loop is impossible; and principle 1 forbids the LLM deciding anything numeric |
| `ParallelAgent` fan-out | `Workflow` with a tuple fan-out + `JoinNode` | `ParallelAgent` is deprecated in google-adk 2.16 (installed source) |
| ORS at `api.openrouteservice.org` | `https://api.heigit.org/openrouteservice` (config) | old host answers 410 Gone |
| Gemini 2.5 Flash | `gemini-3.5-flash-lite` (config) | 2.5 Flash is deprecated |
| Seeded `Random` everywhere | Seeded in simulation; OS CSPRNG for persisted IDs in live mode | a fixed seed would repeat IDs after every restart and collide in Firestore |
| Cache ≥ 10 min | 30 min default | keeps the Open-Meteo grid under the daily free limit |
| Lean repo, no frontend build step | React 19 + Vite + Tailwind in `web/`, built in a Docker stage; only sources and `package-lock.json` are committed (`dist/` and `node_modules/` are ignored) | the redesign uses the amicro motion components, which are React; the build output never enters git, and the runtime image carries no Node |
| One commit per gate | Phases 3–6 were built in parallel and partly landed in combined commits | parallel background build; history was not rewritten |

## Known limitations

* **Single instance by design.** Dispatch commit lock, approve/reject transitions and rate limiters are
  per-process; run more than one instance only after adding Firestore status preconditions.
* **Operator auth is a shared token**, not per-person identity; the audit actor is "operator". Production
  would put Identity-Aware Proxy in front and record the subject.
* **Audit chain is unkeyed SHA-256**: it detects accidental or partial tampering, not an attacker with
  database write access who recomputes the chain (HMAC with a Secret Manager key would fix that).
* **`/api/state` is public read** (fleet positions, stock) — appropriate for the demo dashboard, not for a
  real deployment.
* **Simulation with no `OPERATOR_TOKEN` leaves approve/reject open** — only simulated stock can move;
  live mode refuses to start without a ≥ 32-character token.
* **Monitoring runs only while someone is watching** (Cloud Run scales to zero): the heartbeat is
  driven by dashboard polls or `POST /api/fleet/refresh`. A free external pinger, or Cloud Scheduler
  (needs billing), can call the refresh endpoint for unattended operation.
* **Truck positions are dead-reckoned** along the planned route at `VEHICLE_SPEED_KMH`; there is no
  GPS telemetry intake yet.
* **Request priority** is recorded and explained but does not yet weight allocation or truck choice.
* **Optional real Gemini in simulation**: `SIMULATION_USE_GEMINI=true` + `GOOGLE_API_KEY` makes the
  otherwise-offline demo call Gemini for the rationale (off by default).
* **ORS quota numbers are not re-verified**; the Firestore emulator test is skipped unless
  `FIRESTORE_EMULATOR_HOST` is set; the ORS 429 fixture is hand-written.
* **Deploy path not exercised against real GCP** (scripts only, by rule). On a Starter Tier project
  service-account creation and Cloud Build may be unavailable: use `STARTER_TIER=true` and/or deploy a
  locally built image with `IMAGE=…`. Check memory (512 MiB) after the first deploy.
* Weather cells (0.2°, ~460 km²) exceed ORS's 200 km² avoid-polygon limit, so storms usually use the
  alternatives branch; `WEATHER_GRID_STEP_DEG=0.1` makes avoid-polygons usable.
