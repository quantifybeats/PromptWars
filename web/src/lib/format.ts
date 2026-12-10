// Display formatting shared by the landing page and the console.
import type { OrderStatus, Severity, SupplyItem, VehicleStatus } from "./types";

type Tone = "ok" | "info" | "warn" | "danger" | "neutral";
const STATUS: Record<OrderStatus | VehicleStatus | Severity, [string, Tone]> = {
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

/** Every status is a word; colour only repeats it (1.4.1). */
export function statusLabel(code: string): [string, Tone] {
  return STATUS[code as keyof typeof STATUS] ?? [code, "neutral"];
}

const hm: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
const timeFmt = new Intl.DateTimeFormat(undefined, hm);
const dateTimeFmt = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", ...hm });

/** One 24-hour format everywhere; the date only when it is not today. */
export function fmtTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return (d.toDateString() === new Date().toDateString() ? timeFmt : dateTimeFmt).format(d);
}

export function fmtLatLng(p: { lat: number; lng: number } | null | undefined): string {
  return p ? `${p.lat.toFixed(3)}, ${p.lng.toFixed(3)}` : "";
}

const ITEM_LABEL: Record<SupplyItem, string> = { WATER: "Water", FOOD: "Food", MEDICAL: "Medical", SHELTER: "Shelter" };
export const ITEMS = Object.keys(ITEM_LABEL) as SupplyItem[];
export const itemLabel = (k: SupplyItem): string => ITEM_LABEL[k];

export function fmtItems(items: Partial<Record<SupplyItem, number>>): string {
  return Object.entries(items).map(([k, v]) => `${ITEM_LABEL[k as SupplyItem]} ${v}`).join(", ");
}

export function fmtRoute(r: { distance_km: number; duration_min: number } | null): string {
  if (!r) return "No safe route yet";
  const min = Math.round(r.duration_min);
  const dur = min >= 60 ? `${Math.floor(min / 60)} h ${min % 60} min` : `${min} min`;
  return `${r.distance_km.toFixed(1)} km · ${dur}`;
}

/** "ORDER_CREATED" -> "Order created". */
export const humanize = (code: string): string => code.charAt(0) + code.slice(1).toLowerCase().replaceAll("_", " ");

/** Mean of a GeoJSON ring ([lng, lat] pairs). */
export function ringCentre(ring: [number, number][]): { lat: number; lng: number } {
  const pts = ring.length > 1 ? ring.slice(0, -1) : ring;
  const [lng, lat] = pts.reduce(([a, b], [x, y]) => [a + x, b + y], [0, 0]);
  return { lng: lng / pts.length, lat: lat / pts.length };
}

/** Ray-casting point-in-polygon; ring is [lng, lat] pairs. */
export function pointInRing(p: { lat: number; lng: number }, ring: [number, number][]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > p.lat !== yj > p.lat && p.lng < ((xj - xi) * (p.lat - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}
