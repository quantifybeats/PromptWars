// Client validation mirrors ReliefRequestIn (app/models.py); server 422s map onto the same fields.
import { ITEMS } from "@/lib/format";
import type { Priority, ReliefRequestIn, SupplyItem } from "@/lib/types";

export const MAX_UNITS = 10_000;
export const MAX_NOTES = 500;

export interface FieldError {
  /** Input id, or null for a form-level problem. */
  id: string | null;
  message: string;
  /** Errors in one group (lat + lng "outside the region") clear together. */
  group?: string;
}

export const itemId = (code: SupplyItem): string => `f-item-${code}`;

/** Server field path ("location.lat", "items.WATER", "body.notes") -> input ids ([] = form-level). */
export function fieldIds(path: string): string[] {
  const p = String(path || "").replace(/^body\./, "");
  if (p === "location.lat" || p === "lat") return ["f-lat"];
  if (p === "location.lng" || p === "lng") return ["f-lng"];
  if (p === "location") return ["f-lat", "f-lng"]; // e.g. "outside the operating region"
  if (p.startsWith("items")) {
    const code = p.split(".")[1] as SupplyItem;
    return [ITEMS.includes(code) ? itemId(code) : itemId("WATER")];
  }
  const id = ({ priority: "f-priority", deadline_hours: "f-deadline", notes: "f-notes" } as Record<string, string>)[p];
  return id ? [id] : [];
}

/** Server 422 detail -> field errors. */
export function serverErrors(detail: { field?: string; message?: string }[]): FieldError[] {
  return detail.flatMap((d): FieldError[] => {
    const ids = fieldIds(d.field ?? "");
    const message = String(d.message || "invalid");
    const group = ids.length > 1 ? "location" : undefined;
    return ids.length ? ids.map((id) => ({ id, message, group })) : [{ id: null, message: `${d.field}: ${message}` }];
  });
}

type Field = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

/** null = blank; NaN = text the browser could not parse (validity.badInput), never "blank". */
function readNumber(input: HTMLInputElement): number | null {
  if (input.validity.badInput) return Number.NaN;
  const raw = input.value.trim();
  return raw === "" ? null : Number(raw);
}

/** Build the payload and collect validation errors (same rules as the server). */
export function validate(
  get: (id: string) => Field,
  region: [[number, number], [number, number]] | undefined,
): { errors: FieldError[]; body: ReliefRequestIn } {
  const errors: FieldError[] = [];
  const num = (id: string) => readNumber(get(id) as HTMLInputElement);
  const lat = num("f-lat");
  const lng = num("f-lng");
  if (lat === null || !Number.isFinite(lat) || lat < -90 || lat > 90) {
    errors.push({ id: "f-lat", message: "enter a latitude between -90 and 90" });
  }
  if (lng === null || !Number.isFinite(lng) || lng < -180 || lng > 180) {
    errors.push({ id: "f-lng", message: "enter a longitude between -180 and 180" });
  }
  // Mirrors the server region check: [[minLat, minLng], [maxLat, maxLng]].
  if (region && !errors.length && lat !== null && lng !== null) {
    const [[minLat, minLng], [maxLat, maxLng]] = region;
    if (lat < minLat || lat > maxLat || lng < minLng || lng > maxLng) {
      const message = `outside the operating region (latitude ${minLat} to ${maxLat}, longitude ${minLng} to ${maxLng})`;
      errors.push({ id: "f-lat", message, group: "location" }, { id: "f-lng", message, group: "location" });
    }
  }
  const items: Partial<Record<SupplyItem, number>> = {};
  for (const code of ITEMS) {
    const id = itemId(code);
    const n = num(id);
    if (n === null || n === 0) continue;
    if (!Number.isInteger(n) || n < 0 || n > MAX_UNITS) {
      errors.push({ id, message: `enter a whole number (0 to ${MAX_UNITS.toLocaleString()})` });
    } else {
      items[code] = n;
    }
  }
  if (!Object.keys(items).length && !errors.some((x) => x.id?.startsWith("f-item-"))) {
    errors.push({ id: itemId("WATER"), message: "request at least one unit of any supply" });
  }
  const deadline = num("f-deadline");
  if (deadline === null || !Number.isInteger(deadline) || deadline < 1 || deadline > 72) {
    errors.push({ id: "f-deadline", message: "enter whole hours from 1 to 72" });
  }
  const notes = get("f-notes").value;
  if (notes.length > MAX_NOTES) errors.push({ id: "f-notes", message: `use ${MAX_NOTES} characters or fewer` });
  const body: ReliefRequestIn = {
    location: { lat: lat ?? Number.NaN, lng: lng ?? Number.NaN },
    items,
    priority: get("f-priority").value as Priority,
    deadline_hours: deadline ?? Number.NaN,
    notes,
  };
  return { errors, body };
}
