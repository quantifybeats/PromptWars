// Pure view-model of GET /api/state for the landing page: every figure shown is computed here
// from the live snapshot (nothing invented). Unit-testable without a DOM.
import { ITEMS, itemLabel, ringCentre } from "@/lib/format";
import type { PageConfig } from "@/lib/config";
import type { HazardZone, Severity, StateSnapshot, SupplyItem, VehicleStatus } from "@/lib/types";

export interface DepotStock {
  id: string;
  name: string;
  units: number;
}

export interface Summary {
  now: string;
  vehicles: { total: number; byStatus: Record<VehicleStatus, number> };
  fleet: StateSnapshot["vehicles"];
  awaitingApproval: number;
  hazards: HazardZone[];
  hazardsBySeverity: [Severity, number][];
  stockByItem: { item: SupplyItem; label: string; units: number }[];
  stockTotal: number;
  depots: DepotStock[];
}

const SEVERITY_ORDER: Severity[] = ["EXTREME", "SEVERE", "MODERATE"];
const units = (stock: Partial<Record<SupplyItem, number>>): number =>
  Object.values(stock).reduce((a, b) => a + (b ?? 0), 0);

/** Hazards whose validity window contains the snapshot's clock (the server's, not the browser's). */
export function activeHazards(state: StateSnapshot): HazardZone[] {
  const now = Date.parse(state.now);
  return state.hazards.filter((h) => Date.parse(h.starts_at) <= now && now < Date.parse(h.expires_at));
}

export function summarise(state: StateSnapshot): Summary {
  const byStatus: Record<VehicleStatus, number> = { IDLE: 0, EN_ROUTE: 0, HELD: 0 };
  for (const v of state.vehicles) byStatus[v.status] += 1;

  const hazards = activeHazards(state);
  const hazardsBySeverity = SEVERITY_ORDER.map((s): [Severity, number] => [s, hazards.filter((h) => h.severity === s).length]).filter(
    ([, n]) => n > 0,
  );

  const stockByItem = ITEMS.map((item) => ({
    item,
    label: itemLabel(item),
    units: state.depots.reduce((sum, d) => sum + (d.stock[item] ?? 0), 0),
  }));

  return {
    now: state.now,
    vehicles: { total: state.vehicles.length, byStatus },
    fleet: state.vehicles,
    awaitingApproval: state.orders.filter((o) => o.status === "PENDING_HUMAN_APPROVAL").length,
    hazards,
    hazardsBySeverity,
    stockByItem,
    stockTotal: stockByItem.reduce((sum, s) => sum + s.units, 0),
    depots: state.depots.map((d) => ({ id: d.id, name: d.name, units: units(d.stock) })),
  };
}

/** Hazard centres in the unit square of the operating region (for the radar), clamped to it. */
export function hazardBlips(hazards: HazardZone[], bounds: PageConfig["regionBounds"]) {
  const [[minLat, minLng], [maxLat, maxLng]] = bounds;
  const clamp = (v: number) => Math.min(0.95, Math.max(0.05, v));
  return hazards.map((h) => {
    const c = ringCentre(h.ring);
    return { id: h.id, x: clamp((c.lng - minLng) / (maxLng - minLng)), y: clamp((maxLat - c.lat) / (maxLat - minLat)) };
  });
}

export const plural = (n: number, one: string, many = `${one}s`): string => `${n.toLocaleString()} ${n === 1 ? one : many}`;
