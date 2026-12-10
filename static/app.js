// ReliefSwarm UI entry point (ES module, no framework, no build step).
import { api, errorMessage } from "./api.js";
import { el, fmtTime, pointInRing, statusText } from "./dom.js";
import { initForm } from "./form.js";
import { createMap } from "./map.js";
import { renderTables } from "./tables.js";

const $ = (id) => document.getElementById(id);
const cfg = JSON.parse($("config").textContent);
const LOG_LIMIT = 20;

let state = null; // last /api/state payload
let paused = false;
let pollTimer = null;
let pollDelay = cfg.pollMs || 10000; // doubled on 429 (cap 60 s), reset on success
const MAX_POLL_MS = 60000;

// --- Announcements --------------------------------------------------------------------------

/** Add a line to the visible (non-live) activity log. */
function log(text) {
  const list = $("activity-log");
  const now = new Date().toISOString();
  list.prepend(el("li", {}, el("time", { datetime: now }, fmtTime(now)), ` ${text}`));
  while (list.children.length > LOG_LIMIT) list.lastElementChild.remove();
}

/** Polite live region: dispatches, approvals, rationale. Re-set so repeats are re-announced. */
function announce(text) {
  const region = $("live-status");
  region.textContent = "";
  setTimeout(() => {
    region.textContent = text;
  }, 100);
  log(text);
}

/** Assertive alert: ONLY for new hazards / holds affecting active routes. */
function alertHazard(text) {
  const region = $("hazard-alert");
  region.textContent = "";
  setTimeout(() => {
    region.textContent = text;
  }, 100);
  log(text);
}

// --- State diffing: what is new since the last snapshot? ---------------------------------------

function activeRoutes(s) {
  const byRoute = new Map(s.orders.filter((o) => o.route).map((o) => [o.route.id, o]));
  return s.vehicles
    .filter((v) => v.status === "EN_ROUTE" && byRoute.has(v.route_id))
    .map((v) => {
      const order = byRoute.get(v.route_id);
      return { vehicle: v, order, path: order.route.path.slice(v.progress_index || 0) };
    });
}

function describeChanges(prev, next, tick) {
  const polite = [];
  const urgent = [];
  const before = new Map(prev.orders.map((o) => [o.id, o.status]));
  const heldIds = [];
  for (const o of next.orders) {
    const was = before.get(o.id);
    if (was === o.status) continue;
    if (was === "DISPATCHED" && o.status === "PENDING_HUMAN_APPROVAL") heldIds.push(o.id);
    else if (was && o.status === "DELIVERED") polite.push(`Order ${o.id} delivered.`);
    else if (!was) polite.push(`New order ${o.id}: ${statusText(o.status)}.`);
  }
  const knownHazards = new Set(prev.hazards.map((h) => h.id));
  const fresh = next.hazards.filter((h) => !knownHazards.has(h.id));
  const routes = activeRoutes(prev);
  for (const h of fresh) {
    const hit = routes.filter((r) => r.path.some((p) => pointInRing(p, h.ring)));
    if (hit.length) {
      urgent.push(
        `${statusText(h.severity)} hazard ${h.id} (${h.reason}) crosses the route of ${hit
          .map((r) => r.vehicle.name)
          .join(", ")}.`,
      );
    } else {
      polite.push(`New ${statusText(h.severity).toLowerCase()} hazard ${h.id}: ${h.reason}.`);
    }
  }
  if (heldIds.length) urgent.push(`Held for approval: ${heldIds.join(", ")}.`);
  const count = (v) => (Array.isArray(v) ? v.length : Number(v) || 0);
  const rerouted = count(tick?.rerouted);
  const held = count(tick?.held);
  if ((rerouted || held) && !urgent.length) {
    urgent.push(`${rerouted} truck(s) re-routed and ${held} held because of hazards on their routes.`);
  }
  return { polite, urgent };
}

// --- Rendering ---------------------------------------------------------------------------------

let map = null;
function render(s) {
  renderTables(s);
  map?.render(s);
  $("last-updated").textContent = `Last updated ${fmtTime(new Date().toISOString())}${
    s.now ? `, scenario time ${fmtTime(s.now)}` : ""
  }.${paused ? " Live updates paused." : ""}`;
  document.querySelector("main").dataset.state = "loaded";
}

/** Fetch /api/state, render, and announce what changed (plus an optional lead message).
 * Calls are queued so an action's refresh never reuses a snapshot taken before the action. */
let queue = Promise.resolve();
function refresh(tick = null, lead = "") {
  queue = queue.then(async () => {
    const res = await api("/api/state");
    pollDelay = res.status === 429 ? Math.min(pollDelay * 2, MAX_POLL_MS) : res.ok ? cfg.pollMs || 10000 : pollDelay;
    if (!res.ok || !res.data) {
      $("last-updated").textContent = `Could not refresh: ${errorMessage(res)}`;
      if (lead) announce(lead);
      return;
    }
    const next = res.data;
    const { polite, urgent } = state ? describeChanges(state, next, tick) : { polite: [], urgent: [] };
    state = next;
    render(next);
    if (urgent.length) alertHazard(`Hazard alert: ${urgent.join(" ")}`);
    // After a user action, its own summary is enough; background changes are announced otherwise.
    if (lead) announce(lead);
    else if (polite.length) announce(polite.join(" "));
  }).catch((err) => console.error("refresh failed", err)); // keep the queue alive
  return queue;
}

// --- Polling: modest interval, only while the tab is visible and not paused --------------------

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

$("pause-btn").addEventListener("click", (e) => {
  paused = !paused;
  const btn = e.currentTarget;
  btn.setAttribute("aria-pressed", String(paused));
  btn.textContent = paused ? "Resume live updates" : "Pause live updates";
  announce(paused ? "Live updates paused." : "Live updates resumed.");
  if (paused) clearTimeout(pollTimer);
  else refresh().then(schedule);
});

/** X-Operator-Token header when the operator typed one (kept in memory only, never stored). */
function operatorHeaders() {
  const token = $("f-token")?.value.trim();
  return token ? { "X-Operator-Token": token } : {};
}

// --- Human approval -----------------------------------------------------------------------------

$("orders-table").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-action]");
  if (!btn || btn.getAttribute("aria-disabled") === "true") return;
  const { action, id } = btn.dataset;
  btn.setAttribute("aria-disabled", "true");
  const res = await api(`/api/orders/${encodeURIComponent(id)}/${action}`, {
    method: "POST",
    headers: operatorHeaders(),
  });
  btn.removeAttribute("aria-disabled");
  const message = res.ok
    ? `Order ${id} ${action === "approve" ? "approved and dispatched" : "rejected"}. Status: ${statusText(
        res.data?.status,
      )}.`
    : `Order ${id} not ${action === "approve" ? "approved" : "rejected"}. ${errorMessage(res)}`;
  await refresh(null, message);
  // The button is gone after a decision: keep keyboard focus on that order's row, not <body>.
  if (res.ok || document.activeElement === document.body) {
    document.querySelector(`#orders-table [data-order-id="${CSS.escape(id)}"]`)?.focus();
  }
});

// --- Simulation -----------------------------------------------------------------------------------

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
  const n = (v) => (Array.isArray(v) ? v.length : Number(v) || 0);
  await refresh(
    t,
    `Simulation advanced to ${fmtTime(t.now)}: ${n(t.moved)} moved, ${n(t.delivered)} delivered, ${n(
      t.rerouted,
    )} re-routed, ${n(t.held)} held.`,
  );
});

// --- Boot ---------------------------------------------------------------------------------------

const form = initForm({
  announce,
  log,
  region: cfg.regionBounds,
  async onDispatched(result) {
    const orders = result.orders || [];
    const pending = orders.filter((o) => o.status === "PENDING_HUMAN_APPROVAL").length;
    const shortages = Object.entries(result.shortages || {}).map(([k, v]) => `${k.toLowerCase()} ${v}`);
    // The rationale may echo user text via the LLM: textContent only, labelled, and kept apart
    // from the deterministic orders table that operators decide from.
    const source = result.rationale_source === "llm" ? "AI-generated summary" : "Automatic summary";
    $("rationale-source").textContent = source;
    $("rationale-text").textContent = result.rationale || "";
    $("rationale").hidden = false;
    // Render first (inside refresh) so the new Approve buttons exist when the message is read.
    await refresh(
      null,
      `Request ${result.request?.id ?? ""} planned: ${orders.length} order(s), ${
        orders.length - pending
      } dispatched, ${pending} awaiting approval.${
        shortages.length ? ` Short of ${shortages.join(", ")}.` : ""
      } ${source}: ${result.rationale || "none"}`,
    );
  },
});

try {
  map = createMap(cfg, (p) => form.setLocation(p));
} catch {
  map = null;
}
if (!map) {
  $("map").hidden = true;
  $("map-fallback").hidden = false;
}

refresh().then(schedule);
