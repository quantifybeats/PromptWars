// DOM + formatting helpers. Server data is only ever written with textContent / attributes,
// never innerHTML, so nothing from the API can inject markup (XSS).

/** Create an element: el("td", {className: "x", "aria-label": "y"}, child, "text", ...). */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "className") node.className = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

// Every status is a word (the coloured dot is decoration): never colour alone.
const STATUS = {
  DISPATCHED: ["Dispatched", "info"],
  PENDING_HUMAN_APPROVAL: ["Awaiting approval", "warn"],
  REJECTED: ["Rejected", "danger"],
  DELIVERED: ["Delivered", "ok"],
  IDLE: ["Idle", "neutral"],
  EN_ROUTE: ["En route", "info"],
  HELD: ["Held", "warn"],
  MODERATE: ["Moderate", "warn"],
  SEVERE: ["Severe", "danger"],
  EXTREME: ["Extreme", "danger"],
};

export function statusText(code) {
  return (STATUS[code] || [String(code)])[0];
}

export function badge(code) {
  const [text, tone] = STATUS[code] || [String(code), "neutral"];
  return el("span", { className: `badge badge--${tone}` }, text);
}

/** An identifier (truck, depot, order, hazard) as a mono plate: the page's one signature. */
export function plate(id) {
  return el("span", { className: "plate" }, id);
}

// One 24-hour time format everywhere; the date is added only when it is not today.
const hm = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
const timeFmt = new Intl.DateTimeFormat(undefined, hm);
const dateTimeFmt = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", ...hm });

export function fmtTime(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return (d.toDateString() === new Date().toDateString() ? timeFmt : dateTimeFmt).format(d);
}

export function fmtLatLng(p) {
  return p ? `${Number(p.lat).toFixed(3)}, ${Number(p.lng).toFixed(3)}` : "";
}

export function fmtItems(items) {
  return Object.entries(items || {})
    .map(([k, v]) => `${titleCase(k)} ${v}`)
    .join(", ");
}

function titleCase(item) {
  return item.charAt(0) + item.slice(1).toLowerCase();
}

/** Mean of a GeoJSON ring ([lng, lat] pairs) as {lat, lng}; good enough for a table label. */
export function ringCentre(ring) {
  const pts = ring.slice(0, -1).length ? ring.slice(0, -1) : ring;
  const sum = pts.reduce((acc, [lng, lat]) => [acc[0] + lng, acc[1] + lat], [0, 0]);
  return { lng: sum[0] / pts.length, lat: sum[1] / pts.length };
}

/** Ray-casting point-in-polygon; ring is [lng, lat] pairs. */
export function pointInRing(p, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > p.lat !== yj > p.lat && p.lng < ((xj - xi) * (p.lat - yi)) / (yj - yi) + xi) {
      inside = !inside;
    }
  }
  return inside;
}
