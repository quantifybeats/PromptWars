# ARCHITECTURE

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
