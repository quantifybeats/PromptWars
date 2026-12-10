// Mirrors of the Pydantic models the API returns (app/models.py, mode="json").
export type SupplyItem = "WATER" | "FOOD" | "MEDICAL" | "SHELTER";
export type Priority = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type VehicleStatus = "IDLE" | "EN_ROUTE" | "HELD";
export type OrderStatus = "DISPATCHED" | "PENDING_HUMAN_APPROVAL" | "REJECTED" | "DELIVERED";
export type Severity = "MODERATE" | "SEVERE" | "EXTREME";

export interface LatLng { lat: number; lng: number }
export interface Depot { id: string; name: string; location: LatLng; stock: Partial<Record<SupplyItem, number>> }
export interface Vehicle {
  id: string; name: string; location: LatLng; capacity_units: number;
  status: VehicleStatus; route_id: string | null; progress_index: number;
}
export interface HazardZone {
  id: string; ring: [number, number][]; severity: Severity; reason: string;
  starts_at: string; expires_at: string;
}
export interface RoutePlan {
  id: string; path: LatLng[]; distance_km: number; duration_min: number;
  strategy: string; hazard_clearance_km: number | null;
}
export interface DispatchOrder {
  id: string; request_id: string; depot_id: string; vehicle_id: string | null;
  items: Partial<Record<SupplyItem, number>>; status: OrderStatus; reason: string;
  route: RoutePlan | null; destination: LatLng; created_at: string; updated_at: string;
}
export interface AuditEvent {
  seq: number; timestamp: string; actor: string; action: string; entity_id: string;
  outcome: string; reason: string; hash: string;
}
export interface StateSnapshot {
  now: string; simulation_mode: boolean; hazards: HazardZone[]; vehicles: Vehicle[];
  depots: Depot[]; orders: DispatchOrder[]; audit: AuditEvent[];
}
export interface AgentStep { author: string; output: string }
export interface DispatchResult {
  request: { id: string; created_at: string };
  orders: DispatchOrder[];
  shortages: Partial<Record<SupplyItem, number>>;
  rationale: string;
  rationale_source: "llm" | "template";
  llm_calls: number;
  agent_trace: AgentStep[];
}
export interface ReliefRequestIn {
  location: LatLng;
  items: Partial<Record<SupplyItem, number>>;
  priority: Priority;
  deadline_hours: number;
  notes: string;
}
