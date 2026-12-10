// Thin fetch wrapper for the ReliefSwarm JSON API (same origin only; CSP connect-src 'self').

const TIMEOUT_MS = 20000;

/**
 * Call the API. Resolves to {ok, status, data}; never throws for HTTP errors.
 * Network failures / timeouts resolve to {ok: false, status: 0}.
 */
export async function api(path, { method = "GET", body, headers = {} } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  try {
    const res = await fetch(path, {
      method,
      headers: { Accept: "application/json", ...(body ? { "Content-Type": "application/json" } : {}), ...headers },
      body: body ? JSON.stringify(body) : undefined,
      credentials: "same-origin",
      cache: "no-store",
      signal: ctrl.signal,
    });
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    return { ok: res.ok, status: res.status, data };
  } catch {
    return { ok: false, status: 0, data: null };
  } finally {
    clearTimeout(timer);
  }
}

/** Random idempotency key (crypto.randomUUID needs a secure context; fall back to getRandomValues). */
export function newIdempotencyKey() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

/** Human-readable message for a failed call (no internals leaked; correlation id kept for support). */
export function errorMessage(res) {
  const d = res.data || {};
  switch (res.status) {
    case 0:
      return "Could not reach the server. Check your connection and try again.";
    case 401:
      return "Operator token missing or not accepted.";
    case 409:
      return d.message ? `Not possible: ${d.message}` : "This order changed meanwhile. The list has been refreshed.";
    case 413:
      return "The request is too large. Shorten the notes and try again.";
    case 422:
      return "Some fields need correcting.";
    case 429:
      return "Too many requests. Wait a minute and try again.";
    default:
      return d.correlation_id
        ? `Server error. Reference ${d.correlation_id}.`
        : `Server error (HTTP ${res.status}). Try again shortly.`;
  }
}
