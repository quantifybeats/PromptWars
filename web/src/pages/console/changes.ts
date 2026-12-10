// What changed between two /api/state snapshots, as short sentences for the live regions.
// polite: background news; urgent: hazards / holds that touch active routes (assertive only).
import { pointInRing, statusLabel } from "@/lib/format";
import type { DispatchResult, LatLng, StateSnapshot, Vehicle } from "@/lib/types";

export const PENDING = "PENDING_HUMAN_APPROVAL";

/** POST /api/simulate/tick (app/agents/engine.py TickReport). */
export interface TickReport {
  now: string;
  hazards: number;
  moved: number;
  delivered: number;
  rerouted: number;
  held: number;
}

export interface Changes {
  polite: string[];
  urgent: string[];
  hazardIds: string[];
}

export const NO_CHANGES: Changes = { polite: [], urgent: [], hazardIds: [] };

const word = (code: string): string => statusLabel(code)[0];
const count = (v: unknown): number => (Array.isArray(v) ? v.length : Number(v) || 0);

/** Remaining path of every truck that is en route. */
function activeRoutes(s: StateSnapshot): { vehicle: Vehicle; path: LatLng[] }[] {
  const byRoute = new Map(s.orders.flatMap((o) => (o.route ? [[o.route.id, o.route] as const] : [])));
  return s.vehicles.flatMap((v) => {
    const route = v.status === "EN_ROUTE" && v.route_id ? byRoute.get(v.route_id) : undefined;
    return route ? [{ vehicle: v, path: route.path.slice(v.progress_index || 0) }] : [];
  });
}

export function describeChanges(
  prev: StateSnapshot,
  next: StateSnapshot,
  tick: TickReport | null,
  ownOrders: ReadonlySet<string>,
): Changes {
  const polite: string[] = [];
  const urgent: string[] = [];
  const hazardIds: string[] = [];
  const before = new Map(prev.orders.map((o) => [o.id, o.status]));
  const heldIds: string[] = [];
  for (const o of next.orders) {
    const was = before.get(o.id);
    if (was === o.status || ownOrders.has(o.id)) continue;
    if (was === "DISPATCHED" && o.status === PENDING) heldIds.push(o.id);
    else if (was && o.status === "DELIVERED") polite.push(`Order ${o.id} delivered.`);
    else if (!was) polite.push(`New order ${o.id}: ${word(o.status)}.`);
  }
  const known = new Set(prev.hazards.map((h) => h.id));
  const routes = activeRoutes(prev);
  for (const h of next.hazards.filter((x) => !known.has(x.id))) {
    const hit = routes.filter((r) => r.path.some((p) => pointInRing(p, h.ring)));
    if (hit.length) {
      hazardIds.push(h.id);
      const names = hit.map((r) => r.vehicle.name).join(", ");
      urgent.push(`${word(h.severity)} hazard ${h.id} (${h.reason}) crosses the route of ${names}.`);
    } else {
      polite.push(`New ${word(h.severity).toLowerCase()} hazard ${h.id}: ${h.reason}.`);
    }
  }
  if (heldIds.length) urgent.push(`Held for approval: ${heldIds.join(", ")}.`);
  const rerouted = count(tick?.rerouted);
  const held = count(tick?.held);
  if (rerouted || held) urgent.push(`${rerouted} truck(s) re-routed and ${held} held because of hazards.`);
  return { polite, urgent, hazardIds };
}

export function tickSummary(t: TickReport, time: string): string {
  return `Simulation advanced to ${time}: ${count(t.moved)} moved, ${count(t.delivered)} delivered.`;
}

/** One-line result of a submitted request, for the form status and the polite region. */
export function dispatchSummary(result: DispatchResult): string {
  const orders = result.orders;
  const pending = orders.filter((o) => o.status === PENDING).length;
  const shortages = Object.entries(result.shortages).map(([k, v]) => `${k.toLowerCase()} ${v}`);
  const plural = orders.length === 1 ? "" : "s";
  return (
    `Request ${result.request.id} planned: ${orders.length} order${plural}, ${pending} awaiting approval.` +
    (shortages.length ? ` Short of ${shortages.join(", ")}.` : "")
  );
}
