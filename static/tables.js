// Data tables: the non-visual (and no-JS-map) equivalent of everything on the map.
// Each table is rebuilt only when its data changed, and keyboard focus is restored.
import { badge, el, fmtDateTime, fmtItems, fmtLatLng, fmtTime, ringCentre } from "./dom.js";

const ORDER_RANK = { PENDING_HUMAN_APPROVAL: 0, DISPATCHED: 1, DELIVERED: 2, REJECTED: 3 };
const lastRendered = new Map();

function emptyRow(cols, text) {
  return el("tr", {}, el("td", { colspan: cols }, text));
}

/** Replace tbody rows if the data changed, keeping focus on the "same" control. */
function fill(tableId, data, cols, emptyText, rowFn) {
  const key = JSON.stringify(data);
  if (lastRendered.get(tableId) === key) return;
  lastRendered.set(tableId, key);
  const tbody = document.querySelector(`#${tableId} tbody`);
  const focusKey = tbody.contains(document.activeElement) ? document.activeElement.dataset.focusKey : null;
  tbody.replaceChildren(...(data.length ? data.map(rowFn) : [emptyRow(cols, emptyText)]));
  if (focusKey) tbody.querySelector(`[data-focus-key="${CSS.escape(focusKey)}"]`)?.focus();
}

function routeText(r) {
  if (!r) return "No safe route yet";
  return `${r.distance_km.toFixed(1)} km, about ${Math.round(r.duration_min)} min`;
}

function orderRow(o) {
  const actions = el("td", {});
  if (o.status === "PENDING_HUMAN_APPROVAL") {
    // Accessible names include the order ID ("Approve order ORD-...") and contain the visible label.
    actions.append(
      el(
        "button",
        {
          type: "button",
          className: "btn btn--small btn--primary",
          "aria-label": `Approve order ${o.id}`,
          dataset: { action: "approve", id: o.id, focusKey: `approve:${o.id}` },
        },
        el("span", { "aria-hidden": "true" }, "✓ "),
        "Approve",
      ),
      " ",
      el(
        "button",
        {
          type: "button",
          className: "btn btn--small btn--danger",
          "aria-label": `Reject order ${o.id}`,
          dataset: { action: "reject", id: o.id, focusKey: `reject:${o.id}` },
        },
        el("span", { "aria-hidden": "true" }, "✕ "),
        "Reject",
      ),
    );
  } else {
    actions.append(el("span", { className: "muted" }, "None needed"));
  }
  return el(
    "tr",
    {},
    el("th", { scope: "row", tabindex: "-1", dataset: { orderId: o.id, focusKey: `order:${o.id}` } }, o.id),
    el("td", {}, badge(o.status)),
    el("td", {}, fmtItems(o.items)),
    el("td", {}, o.depot_id),
    el("td", {}, o.vehicle_id || "Unassigned"),
    el("td", {}, routeText(o.route)),
    el("td", {}, o.reason),
    actions,
  );
}

export function renderTables(state) {
  const orders = [...state.orders].sort(
    (a, b) => (ORDER_RANK[a.status] ?? 9) - (ORDER_RANK[b.status] ?? 9) || b.updated_at.localeCompare(a.updated_at),
  );
  fill("orders-table", orders, 8, "No orders yet. Submit a request above.", orderRow);

  fill("vehicles-table", state.vehicles, 6, "No trucks.", (v) =>
    el(
      "tr",
      {},
      el("th", { scope: "row" }, v.id),
      el("td", {}, v.name),
      el("td", {}, badge(v.status)),
      el("td", {}, String(v.capacity_units)),
      el("td", {}, fmtLatLng(v.location)),
      el("td", {}, v.route_id || "None"),
    ),
  );

  fill("hazards-table", state.hazards, 6, "No active weather hazards.", (h) =>
    el(
      "tr",
      {},
      el("th", { scope: "row" }, h.id),
      el("td", {}, badge(h.severity)),
      el("td", {}, h.reason),
      el("td", {}, fmtLatLng(ringCentre(h.ring))),
      el("td", {}, fmtDateTime(h.starts_at)),
      el("td", {}, fmtDateTime(h.expires_at)),
    ),
  );

  fill("depots-table", state.depots, 7, "No depots.", (d) =>
    el(
      "tr",
      {},
      el("th", { scope: "row" }, d.id),
      el("td", {}, d.name),
      ...["WATER", "FOOD", "MEDICAL", "SHELTER"].map((k) => el("td", {}, String(d.stock?.[k] ?? 0))),
      el("td", {}, fmtLatLng(d.location)),
    ),
  );

  fill("audit-table", state.audit, 8, "No decisions recorded yet.", (a) =>
    el(
      "tr",
      {},
      el("th", { scope: "row" }, String(a.seq)),
      el("td", {}, el("time", { datetime: a.timestamp }, fmtTime(a.timestamp))),
      el("td", {}, a.actor),
      el("td", {}, a.action),
      el("td", {}, a.entity_id),
      el("td", {}, a.outcome),
      el("td", {}, a.reason),
      el("td", {}, el("code", {}, a.hash.slice(0, 10))),
    ),
  );
}
