// Tables: text equivalent of the map. Keyed row updates keep focus.
import { badge, el, fmtItems, fmtLatLng, fmtTime, plate, ringCentre } from "./dom.js";

const ORDER_RANK = { PENDING_HUMAN_APPROVAL: 0, DISPATCHED: 1, DELIVERED: 2, REJECTED: 3 };
const rowCache = new Map(); // tableId -> Map(rowKey -> {sig, tr})
const EMPTY = "\u0000empty";

/**
 * Keyed update of a table body: unchanged rows are kept (same DOM nodes), changed rows replaced,
 * stale rows removed. Focus is preserved, or moved to the row header / table if its
 * control was removed (never dropped to <body>).
 */
function fill(tableId, data, cols, emptyText, rowFn, keyFn = (x) => x.id) {
  const tbody = document.querySelector(`#${tableId} tbody`);
  const cache = rowCache.get(tableId) || new Map();
  const active = tbody.contains(document.activeElement) ? document.activeElement : null;
  const activeRow = active?.closest("tr")?.dataset.key;
  const activeFocusKey = active?.dataset.focusKey;

  const next = new Map();
  const rows = data.length ? data : [EMPTY];
  for (const item of rows) {
    const key = item === EMPTY ? EMPTY : String(keyFn(item));
    const sig = item === EMPTY ? emptyText : JSON.stringify(item);
    const old = cache.get(key);
    let tr = old && old.sig === sig ? old.tr : null;
    tr ||= item === EMPTY ? el("tr", {}, el("td", { colspan: cols }, emptyText)) : rowFn(item);
    tr.dataset.key = key;
    next.set(key, { sig, tr });
  }
  for (const [key, { tr }] of cache) if (next.get(key)?.tr !== tr) tr.remove(); // stale or replaced
  let cursor = tbody.firstElementChild;
  for (const { tr } of next.values()) {
    if (tr === cursor) cursor = cursor.nextElementSibling;
    else tbody.insertBefore(tr, cursor); // moves or inserts only rows out of place
  }
  rowCache.set(tableId, next);

  if (!active || document.activeElement === active) return;
  if (active.isConnected) {
    active.focus(); // a moved row loses focus in some browsers: put it back
    return;
  }
  const target =
    (activeFocusKey && tbody.querySelector(`[data-focus-key="${CSS.escape(activeFocusKey)}"]`)) ||
    (activeRow && tbody.querySelector(`tr[data-key="${CSS.escape(activeRow)}"] th[tabindex]`)) ||
    tbody.closest("table"); // tables carry tabindex="-1"
  target?.focus();
}

/**
 * A table wrapper is a focusable, named scroll region only while its table overflows
 * (keyboard users can then scroll it); otherwise it is a plain div with no extra tab stop.
 */
function syncScrollRegion(wrap) {
  const overflows = wrap.scrollWidth > wrap.clientWidth + 1;
  if (overflows) {
    wrap.setAttribute("role", "region");
    wrap.setAttribute("tabindex", "0");
    wrap.setAttribute("aria-labelledby", wrap.querySelector("caption").id);
  } else if (document.activeElement !== wrap) {
    for (const attr of ["role", "tabindex", "aria-labelledby"]) wrap.removeAttribute(attr);
  }
}

const resizeWatch = new ResizeObserver((entries) => {
  for (const entry of entries) syncScrollRegion(entry.target);
});
for (const wrap of document.querySelectorAll(".table-wrap")) resizeWatch.observe(wrap);

function routeText(r) {
  if (!r) return "No safe route yet";
  const min = Math.round(r.duration_min);
  return `${r.distance_km.toFixed(1)} km · ${min >= 60 ? `${Math.floor(min / 60)} h ${min % 60} min` : `${min} min`}`;
}

const human = (code) => code.charAt(0) + code.slice(1).toLowerCase().replaceAll("_", " ");

function orderRow(o) {
  const actions = el("td", {});
  if (o.status === "PENDING_HUMAN_APPROVAL") {
    // Names carry the order id and contain the visible label (2.5.3).
    actions.append(
      el(
        "button",
        {
          type: "button",
          className: "btn btn--small btn--primary",
          "aria-label": `Approve order ${o.id}`,
          dataset: { action: "approve", id: o.id, focusKey: `approve:${o.id}` },
        },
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
        "Reject",
      ),
    );
  } else {
    actions.append(el("span", { className: "muted" }, "None needed"));
  }
  return el(
    "tr",
    {},
    el("th", { scope: "row", tabindex: "-1", dataset: { orderId: o.id, focusKey: `order:${o.id}` } }, plate(o.id)),
    el("td", {}, badge(o.status)),
    el("td", {}, fmtItems(o.items)),
    el("td", {}, plate(o.depot_id)),
    el("td", {}, o.vehicle_id ? plate(o.vehicle_id) : "Unassigned"),
    el("td", { className: "nowrap" }, routeText(o.route)),
    el("td", { className: "why" }, o.reason),
    actions,
  );
}

export function renderTables(state) {
  const orders = [...state.orders].sort(
    (a, b) =>
      (ORDER_RANK[a.status] ?? 9) - (ORDER_RANK[b.status] ?? 9) ||
      b.updated_at.localeCompare(a.updated_at) ||
      a.id.localeCompare(b.id),
  );
  fill("orders-table", orders, 8, "No orders yet. Submit a request above.", orderRow);

  fill("vehicles-table", state.vehicles, 6, "No trucks.", (v) =>
    el(
      "tr",
      {},
      el("th", { scope: "row" }, plate(v.id)),
      el("td", {}, v.name),
      el("td", {}, badge(v.status)),
      el("td", {}, String(v.capacity_units)),
      el("td", { className: "nowrap" }, fmtLatLng(v.location)),
      el("td", {}, v.route_id ? plate(v.route_id) : "None"),
    ),
  );

  fill("hazards-table", state.hazards, 6, "No active weather hazards.", (h) =>
    el(
      "tr",
      {},
      el("th", { scope: "row" }, plate(h.id)),
      el("td", {}, badge(h.severity)),
      el("td", {}, h.reason),
      el("td", { className: "nowrap" }, fmtLatLng(ringCentre(h.ring))),
      el("td", {}, fmtTime(h.starts_at)),
      el("td", {}, fmtTime(h.expires_at)),
    ),
  );

  fill("depots-table", state.depots, 7, "No depots.", (d) =>
    el(
      "tr",
      {},
      el("th", { scope: "row" }, plate(d.id)),
      el("td", {}, d.name),
      ...["WATER", "FOOD", "MEDICAL", "SHELTER"].map((k) =>
        el("td", {}, (d.stock?.[k] ?? 0).toLocaleString()),
      ),
      el("td", { className: "nowrap" }, fmtLatLng(d.location)),
    ),
  );

  fill("audit-table", state.audit, 8, "No decisions recorded yet.", auditRow, (a) => a.seq);
  for (const wrap of document.querySelectorAll(".table-wrap")) syncScrollRegion(wrap); // content may widen
}

function auditRow(a) {
  return el(
    "tr",
    {},
    el("th", { scope: "row" }, String(a.seq)),
    el("td", {}, el("time", { datetime: a.timestamp }, fmtTime(a.timestamp))),
    el("td", {}, el("code", {}, a.actor)),
    el("td", {}, human(a.action)),
    el("td", {}, plate(a.entity_id)),
    el("td", {}, human(a.outcome)),
    el("td", { className: "why" }, a.reason),
    el("td", {}, el("code", {}, a.hash.slice(0, 10))),
  );
}
