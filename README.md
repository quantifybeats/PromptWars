# ReliefSwarm — autonomous emergency-response & supply-logistics swarm

**ReliefSwarm** coordinates essential supply distribution during disasters with a network of
specialised agents built on **Google ADK**. The **WeatherHazardAgent** *monitors weather*
(Open-Meteo grid → hazard polygons), the **FleetAgent** tracks *vehicle locations*, the
**InventoryAgent** *identifies available supplies* per depot, the **RoutingAgent** *determines
safe delivery routes* (openrouteservice + a shapely safety net), and the **DispatchCoordinator**
*autonomously coordinates relief orders*: **Google OR-Tools** allocates stock (min-cost flow)
and assigns trucks (CVRPTW), a deterministic **guardrail** decides what may dispatch without a
human, and **one Gemini call** explains the decision. A re-planning loop re-routes only the
trucks whose remaining path is crossed by a new hazard — or holds them and asks a human.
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
| Leaflet + OpenStreetMap tiles | Free map; Leaflet pinned with SRI | [templates/index.html](templates/index.html) |

## Scoring criteria → evidence

<!-- EVIDENCE_TABLE -->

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

```bash
uv run uvicorn app.api:create_app --factory --port 8080
```

Open http://localhost:8080 — submit a request, press **Advance simulation**, approve held orders.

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
* **Human approval re-checks safety**: approving a held order re-plans with current hazards; a
  human can waive thresholds, never safety (`APPROVE_BLOCKED` is audited).
* **Audit**: every event stores SHA-256 of the previous one ([app/tools/audit.py](app/tools/audit.py));
  `verify_chain` pinpoints the first tampered/deleted event.
* **Failure behaviour**: Gemini down/slow/garbage → template rationale, dispatch unaffected.
  Routing provider down → `NO_SAFE_ROUTE` → human. Stock race → order held, never oversold.
* **Prompt injection**: user `notes` go only inside an escaped `<dispatch_data>` JSON block, the
  system instruction marks it untrusted, the coordinator has an empty tool allowlist, replies
  must validate against `Rationale` and are only ever displayed.

## Cost & quota

<!-- QUOTA_SECTION -->

## Attribution & licences

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL) ·
[Weather data by Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0) ·
Routing by [openrouteservice](https://openrouteservice.org/) (HeiGIT) ·
[Leaflet](https://leafletjs.com/) (BSD-2-Clause).

## Deviations from spec

<!-- DEVIATIONS -->

## Known limitations

<!-- LIMITATIONS -->
