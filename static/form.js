// Relief request form: client validation mirroring the server model (app/models.py
// ReliefRequestIn), server 422 errors mapped back onto fields, focusable error summary.
import { api, errorMessage, newIdempotencyKey } from "./api.js";
import { el } from "./dom.js";

const ITEMS = ["WATER", "FOOD", "MEDICAL", "SHELTER"];
const MAX_UNITS = 10000;
const MAX_NOTES = 500;

const $ = (id) => document.getElementById(id);

/** Server field path (e.g. "location.lat", "items.WATER") -> input ids ([] = form-level). */
function fieldIds(path) {
  const p = String(path || "").replace(/^body\./, "");
  if (p === "location.lat" || p === "lat") return ["f-lat"];
  if (p === "location.lng" || p === "lng") return ["f-lng"];
  if (p === "location") return ["f-lat", "f-lng"]; // e.g. "outside the operating region"
  if (p.startsWith("items")) {
    const code = p.split(".")[1];
    return [ITEMS.includes(code) ? `f-item-${code}` : "f-item-WATER"];
  }
  const id = { priority: "f-priority", deadline_hours: "f-deadline", notes: "f-notes" }[p];
  return id ? [id] : [];
}

function labelOf(id) {
  return document.querySelector(`label[for="${id}"]`)?.textContent.trim() || "Request";
}

export function initForm({ announce, log, onDispatched, region }) {
  const form = $("request-form");
  const summary = $("error-summary");
  const list = $("error-list");
  const notes = $("f-notes");
  const count = $("notes-count");
  const countLive = $("notes-count-live");
  let busy = false;
  let idemKey = null; // reused only when a previous attempt got no response (safe retry)
  const COUNT_STEPS = [50, 10, 0]; // screen readers hear the counter only at these points
  let countStep = null;

  /** Remove one field's error state (and its summary entry). */
  function clearField(input) {
    input.removeAttribute("aria-invalid");
    const errId = `${input.id}-error`;
    const ids = (input.getAttribute("aria-describedby") || "").split(" ").filter((x) => x && x !== errId);
    if (ids.length) input.setAttribute("aria-describedby", ids.join(" "));
    else input.removeAttribute("aria-describedby");
    const err = $(errId);
    err.hidden = true;
    err.replaceChildren();
    for (const li of list.querySelectorAll(`li[data-field="${input.id}"]`)) li.remove();
    if (!list.children.length) summary.hidden = true;
  }

  form.addEventListener("input", (e) => {
    idemKey = null; // any edit makes it a new submission: a stale key can never replay a result
    if (e.target.getAttribute("aria-invalid") === "true") clearField(e.target);
  });

  // Character counter: visible text always; announced only when crossing 50, 10 and 0 left.
  notes.addEventListener("input", () => {
    const left = MAX_NOTES - notes.value.length;
    count.textContent = `${left} character${left === 1 ? "" : "s"} remaining`;
    const step = COUNT_STEPS.filter((s) => left <= s).at(-1) ?? null;
    if (step !== countStep && step !== null) countLive.textContent = count.textContent;
    countStep = step;
  });

  function clearErrors() {
    for (const input of form.querySelectorAll("[aria-invalid]")) clearField(input);
    summary.hidden = true;
    list.replaceChildren();
  }

  /** errors: [{id: inputId|null, message}] */
  function showErrors(errors) {
    clearErrors();
    for (const { id, message } of errors) {
      const input = id && $(id);
      const text = input ? `${labelOf(id)}: ${message}` : message;
      if (input && !input.hasAttribute("aria-invalid")) {
        input.setAttribute("aria-invalid", "true");
        const errId = `${id}-error`;
        const err = $(errId);
        err.append(el("span", { className: "visually-hidden" }, "Error: "), message);
        err.hidden = false;
        const ids = (input.getAttribute("aria-describedby") || "").split(" ").filter(Boolean);
        input.setAttribute("aria-describedby", [errId, ...ids].join(" "));
      }
      const link = input ? el("a", { href: `#${id}` }, text) : el("span", {}, text);
      list.append(el("li", { dataset: input ? { field: id } : {} }, link));
    }
    $("form-status-text").textContent = "Request not sent. Correct the problems listed above.";
    summary.hidden = false;
    summary.focus();
  }

  // Summary links move focus to the field (fragment navigation alone only scrolls).
  list.addEventListener("click", (e) => {
    const a = e.target.closest("a[href^='#']");
    if (!a) return;
    e.preventDefault();
    $(a.getAttribute("href").slice(1))?.focus();
  });

  function readNumber(id) {
    const raw = $(id).value.trim();
    return raw === "" ? null : Number(raw);
  }

  /** Build the payload and collect validation errors (same rules as the server). */
  function validate() {
    const errors = [];
    const lat = readNumber("f-lat");
    const lng = readNumber("f-lng");
    if (lat === null || !Number.isFinite(lat) || lat < -90 || lat > 90) {
      errors.push({ id: "f-lat", message: "enter a latitude between -90 and 90" });
    }
    if (lng === null || !Number.isFinite(lng) || lng < -180 || lng > 180) {
      errors.push({ id: "f-lng", message: "enter a longitude between -180 and 180" });
    }
    // Mirrors the server's operating-region check (region = [[minLat, minLng], [maxLat, maxLng]]).
    if (region && !errors.length) {
      const [[minLat, minLng], [maxLat, maxLng]] = region;
      if (lat < minLat || lat > maxLat || lng < minLng || lng > maxLng) {
        const message = `outside the operating region (latitude ${minLat} to ${maxLat}, longitude ${minLng} to ${maxLng})`;
        errors.push({ id: "f-lat", message }, { id: "f-lng", message });
      }
    }
    const items = {};
    for (const code of ITEMS) {
      const id = `f-item-${code}`;
      const n = readNumber(id);
      if (n === null || n === 0) continue;
      if (!Number.isInteger(n) || n < 0 || n > MAX_UNITS) {
        errors.push({ id, message: `enter a whole number from 0 to ${MAX_UNITS.toLocaleString()}` });
      } else {
        items[code] = n;
      }
    }
    if (!Object.keys(items).length && !errors.some((x) => x.id?.startsWith("f-item-"))) {
      errors.push({ id: "f-item-WATER", message: "request at least one unit of any supply" });
    }
    const deadline = readNumber("f-deadline");
    if (deadline === null || !Number.isInteger(deadline) || deadline < 1 || deadline > 72) {
      errors.push({ id: "f-deadline", message: "enter whole hours from 1 to 72" });
    }
    if (notes.value.length > MAX_NOTES) {
      errors.push({ id: "f-notes", message: `use ${MAX_NOTES} characters or fewer` });
    }
    const body = {
      location: { lat, lng },
      items,
      priority: $("f-priority").value,
      deadline_hours: deadline,
      notes: notes.value,
    };
    return { errors, body };
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (busy) return;
    const { errors, body } = validate();
    if (errors.length) {
      showErrors(errors);
      return;
    }
    clearErrors();
    busy = true;
    const btn = $("submit-btn");
    btn.setAttribute("aria-disabled", "true"); // stays focusable (disabled would drop focus)
    announce("Submitting request…");
    idemKey ||= newIdempotencyKey();
    const res = await api("/api/requests", {
      method: "POST",
      body,
      headers: { "Idempotency-Key": idemKey },
    });
    if (res.status !== 0) idemKey = null; // got an answer (incl. idempotency_conflict): next try is new
    busy = false;
    btn.removeAttribute("aria-disabled");

    if (res.ok && res.data) {
      await onDispatched(res.data);
      return;
    }
    if (res.status === 422 && Array.isArray(res.data?.detail)) {
      showErrors(
        res.data.detail.flatMap((d) => {
          const ids = fieldIds(d.field);
          const message = String(d.message || "invalid");
          return ids.length ? ids.map((id) => ({ id, message })) : [{ id: null, message: `${d.field}: ${message}` }];
        }),
      );
    } else {
      showErrors([{ id: null, message: errorMessage(res) }]);
    }
    log(`Request not sent: ${errorMessage(res)}`);
  });

  return {
    /** Fill the location from a map click. */
    setLocation({ lat, lng }) {
      $("f-lat").value = lat.toFixed(4);
      $("f-lng").value = lng.toFixed(4);
      announce(`Location set from map: ${lat.toFixed(4)}, ${lng.toFixed(4)}.`);
    },
  };
}
