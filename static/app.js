// ReliefSwarm UI entry point (ES module, no framework, no build step).
import { api, errorMessage } from "./api.js";
import { el, fmtTime, pointInRing, statusText } from "./dom.js";
import { initForm } from "./form.js";
import { createMap } from "./map.js";
import { renderTables } from "./tables.js";

const $ = (id) => document.getElementById(id);
const cfg = JSON.parse($("config").textContent);
const LOG_LIMIT = 20;
const POLL_MS = cfg.pollMs || 10000;
const MAX_POLL_MS = 60000;
const PENDING = "PENDING_HUMAN_APPROVAL";

let state = null; // last /api/state payload
let paused = false;
let pollTimer = null;
let pollDelay = POLL_MS; // doubled on 429 (cap 60 s), reset on success
let online = true; // last poll succeeded (announce only the transitions)
let alertHazards = null; // hazard IDs behind the visible alert (null = no alert shown)

// --- Announcements

/** Add a line to the visible (non-live) activity log. */
function log(text) {
  const list = $("activity-log");
  const now = new Date().toISOString();
  list.prepend(el("li", {}, el("time", { datetime: now }, fmtTime(now)), ` ${text}`));
  while (list.children.length > LOG_LIMIT) list.lastElementChild.remove();
}

/** Set live text in place (no flicker); an identical repeat gets a zero-width space to re-announce. */
function speak(region, text) {
  region.textContent = text && region.textContent === text ? `${text}\u200B` : text;
}

/** Polite live region: short summaries of dispatches, approvals and background changes. */
function announce(text) {
  speak($("live-status"), text);
  log(text);
}

/** Assertive alert: ONLY new hazards / holds affecting active routes. It stays until dismissed
 * or until every hazard it names has gone. */
function alertHazard(text, hazardIds = []) {
  speak($("hazard-alert"), text);
  $("hazard-dismiss").hidden = !text;
  alertHazards = text ? new Set(hazardIds) : null;
  if (text) log(text);
}

function dismissAlert() {
  const hadFocus = document.activeElement === $("hazard-dismiss");
  alertHazard("");
  if (hadFocus) document.querySelector("main").focus(); // never strand focus on a hidden button
}
$("hazard-dismiss").addEventListener("click", dismissAlert);

// --- State diffing: what is new since the last snapshot?

function activeRoutes(s) {
  const byRoute = new Map(s.orders.filter((o) => o.route).map((o) => [o.route.id, o]));
  return s.vehicles
    .filter((v) => v.status === "EN_ROUTE" && byRoute.has(v.route_id))
    .map((v) => ({ vehicle: v, path: byRoute.get(v.route_id).route.path.slice(v.progress_index || 0) }));
}

const count = (v) => (Array.isArray(v) ? v.length : Number(v) || 0);

/** polite: background news; urgent: hazards/holds on active routes (assertive only). */
function describeChanges(prev, next, tick, ownOrders) {
  const polite = [];
  const urgent = [];
  const hazardIds = [];
  const before = new Map(prev.orders.map((o) => [o.id, o.status]));
  const heldIds = [];
  for (const o of next.orders) {
    const was = before.get(o.id);
    if (was === o.status || ownOrders.has(o.id)) continue;
    if (was === "DISPATCHED" && o.status === PENDING) heldIds.push(o.id);
    else if (was && o.status === "DELIVERED") polite.push(`Order ${o.id} delivered.`);
    else if (!was) polite.push(`New order ${o.id}: ${statusText(o.status)}.`);
  }
  const knownHazards = new Set(prev.hazards.map((h) => h.id));
  const routes = activeRoutes(prev);
  for (const h of next.hazards.filter((x) => !knownHazards.has(x.id))) {
    const hit = routes.filter((r) => r.path.some((p) => pointInRing(p, h.ring)));
    if (hit.length) {
      hazardIds.push(h.id);
      const names = hit.map((r) => r.vehicle.name).join(", ");
      urgent.push(`${statusText(h.severity)} hazard ${h.id} (${h.reason}) crosses the route of ${names}.`);
    } else {
      polite.push(`New ${statusText(h.severity).toLowerCase()} hazard ${h.id}: ${h.reason}.`);
    }
  }
  if (heldIds.length) urgent.push(`Held for approval: ${heldIds.join(", ")}.`);
  const rerouted = count(tick?.rerouted);
  const held = count(tick?.held);
  if (rerouted || held) urgent.push(`${rerouted} truck(s) re-routed and ${held} held because of hazards.`);
  return { polite, urgent, hazardIds };
}

// --- Rendering

let map = null;

/** "Review N orders awaiting approval" link under the submit button (hidden when none). */
function renderReviewLink(s) {
  const n = s.orders.filter((o) => o.status === PENDING).length;
  const link = $("review-link");
  link.hidden = n === 0;
  link.textContent = `Review ${n} order${n === 1 ? "" : "s"} awaiting approval`;
}

let updatedAt = "";
function renderStamp() {
  $("last-updated").textContent = `${updatedAt}${paused ? " Live updates paused." : " Live updates on."}`;
}

function render(s) {
  renderTables(s);
  map?.render(s);
  renderReviewLink(s);
  updatedAt = `Last updated ${fmtTime(new Date().toISOString())}${s.now ? `, scenario time ${fmtTime(s.now)}` : ""}.`;
  renderStamp();
  document.querySelector("main").dataset.state = "loaded";
}

/** Fetch state, render, announce `lead` (the user's action) + background news. Queued, so an
 * action's refresh never reuses a snapshot taken before the action. */
let queue = Promise.resolve();
function refresh({ tick = null, lead = "", ownOrders = new Set() } = {}) {
  queue = queue
    .then(async () => {
      const res = await api("/api/state");
      pollDelay = res.status === 429 ? Math.min(pollDelay * 2, MAX_POLL_MS) : res.ok ? POLL_MS : pollDelay;
      if (!res.ok || !res.data) {
        $("last-updated").textContent = `Could not refresh: ${errorMessage(res)}`;
        const lost = online ? `Live updates interrupted: ${errorMessage(res)}` : "";
        online = false;
        if (lead || lost) announce([lead, lost].filter(Boolean).join(" "));
        return;
      }
      const recovered = online ? "" : "Live updates restored.";
      online = true;
      const next = res.data;
      const { polite, urgent, hazardIds } = state
        ? describeChanges(state, next, tick, ownOrders)
        : { polite: [], urgent: [], hazardIds: [] };
      state = next;
      render(next);
      if (urgent.length) alertHazard(`Hazard alert: ${urgent.join(" ")}`, hazardIds);
      else if (alertHazards?.size && !next.hazards.some((h) => alertHazards.has(h.id))) dismissAlert();
      const text = [lead, recovered, ...polite].filter(Boolean).join(" ");
      if (text) announce(text);
    })
    .catch((err) => console.error("refresh failed", err)); // keep the queue alive
  return queue;
}

// --- Polling: modest interval, only while the tab is visible and not paused

function schedule() {
  clearTimeout(pollTimer);
  if (!paused && document.visibilityState === "visible") {
    pollTimer = setTimeout(async () => {
      await refresh();
      schedule();
    }, pollDelay);
  }
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && !paused) refresh().then(schedule);
  else clearTimeout(pollTimer);
});

// Fixed label; the toggle state is carried by aria-pressed (and the "Last updated" line).
$("pause-btn").addEventListener("click", (e) => {
  paused = !paused;
  e.currentTarget.setAttribute("aria-pressed", String(paused)); // CSS shows a visible "paused" marker
  renderStamp();
  if (paused) {
    clearTimeout(pollTimer);
    announce("Live updates paused.");
  } else {
    refresh({ lead: "Live updates resumed." }).then(schedule);
  }
});

/** X-Operator-Token header when the operator typed one (kept in memory only, never stored). */
function operatorHeaders() {
  const token = $("f-token")?.value.trim();
  return token ? { "X-Operator-Token": token } : {};
}

function focusOrderRow(id) {
  document.querySelector(`#orders-table th[data-order-id="${CSS.escape(id)}"]`)?.focus();
}

// --- Human approval

$("orders-table").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-action]");
  if (!btn || btn.getAttribute("aria-disabled") === "true") return;
  const { action, id } = btn.dataset;
  const cell = btn.closest("td");
  const rowButtons = [...cell.querySelectorAll("button[data-action]")];
  // While in flight, both decisions for this order are unavailable (and the cell is busy).
  for (const b of rowButtons) b.setAttribute("aria-disabled", "true");
  cell.setAttribute("aria-busy", "true");
  const working = el("span", { className: "busy" }, "Working\u2026"); // visible busy state
  cell.append(working);
  const res = await api(`/api/orders/${encodeURIComponent(id)}/${action}`, {
    method: "POST",
    headers: operatorHeaders(),
  });
  for (const b of rowButtons) b.removeAttribute("aria-disabled");
  cell.removeAttribute("aria-busy");
  working.remove();
  const lead = res.ok
    ? `Order ${id} ${action === "approve" ? "approved and dispatched" : "rejected"}.`
    : `Order ${id} not ${action === "approve" ? "approved" : "rejected"}. ${errorMessage(res)}`;
  await refresh({ lead, ownOrders: new Set([id]) });
  // Only rescue focus if it was lost with the removed cell; never steal it from elsewhere.
  const active = document.activeElement;
  if (active === document.body || (!cell.isConnected && cell.contains(active))) focusOrderRow(id);
});

// "Review N orders awaiting approval": focus the first pending order's row header.
$("review-link").addEventListener("click", (e) => {
  const first = state?.orders.find((o) => o.status === PENDING);
  if (!first) return;
  e.preventDefault();
  focusOrderRow(first.id);
});

// --- Simulation

$("tick-btn")?.addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  if (!cfg.simulationMode || btn.getAttribute("aria-disabled") === "true") return;
  btn.setAttribute("aria-disabled", "true");
  const res = await api("/api/simulate/tick", { method: "POST", headers: operatorHeaders() });
  btn.removeAttribute("aria-disabled");
  if (!res.ok || !res.data) {
    announce(`Simulation not advanced. ${errorMessage(res)}`);
    return;
  }
  const t = res.data;
  // Re-routed / held counts go only to the assertive hazard alert (via describeChanges).
  await refresh({
    tick: t,
    lead: `Simulation advanced to ${fmtTime(t.now)}: ${count(t.moved)} moved, ${count(t.delivered)} delivered.`,
  });
});

// --- Boot

const form = initForm({
  announce,
  log,
  region: cfg.regionBounds,
  async onDispatched(result) {
    const orders = result.orders || [];
    const pending = orders.filter((o) => o.status === PENDING).length;
    const shortages = Object.entries(result.shortages || {}).map(([k, v]) => `${k.toLowerCase()} ${v}`);
    const summary = `Request ${result.request?.id ?? ""} planned: ${orders.length} order${
      orders.length === 1 ? "" : "s"
    }, ${pending} awaiting approval.${shortages.length ? ` Short of ${shortages.join(", ")}.` : ""}`;
    // Rationale may echo user text via the LLM: textContent only, labelled, apart from the table.
    $("rationale-source").textContent =
      result.rationale_source === "llm" ? "AI-generated summary" : "Automatic summary";
    $("rationale-text").textContent = result.rationale || "";
    $("rationale").hidden = false;
    $("form-status-text").textContent = summary;
    // Render first (inside refresh) so the new Approve buttons exist when the summary is read.
    await refresh({ lead: summary, ownOrders: new Set(orders.map((o) => o.id)) });
  },
});

try {
  map = createMap(cfg, (p) => form.setLocation(p));
} catch {
  map = null;
}
if (!map) {
  // Without the map, its help text, skip link and legend would only confuse.
  for (const node of document.querySelectorAll("#map, .map-only")) node.hidden = true;
  $("map-fallback").hidden = false;
}

refresh().then(schedule);
