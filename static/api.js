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
      headers: { Accept: "application/json", ...(method !== "GET" ? { "Content-Type": "application/json" } : {}), ...headers },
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
      return d.error === "operator_token_required"
        ? "An operator token is required. Enter it in the Activity panel."
        : "Operator token not accepted.";
    case 404:
      return "Not found. It may have been removed; the list has been refreshed.";
    case 409:
      if (d.error === "idempotency_conflict") return "This submission clashed with an earlier one. Submit again.";
      return d.message ? `Not possible: ${d.message}` : "This order changed meanwhile. The list has been refreshed.";
    case 413:
      return "The request is too large. Shorten the notes and try again.";
    case 415:
      return "The request format was not accepted. Reload the page and try again.";
    case 422:
      return "Some fields need correcting.";
    case 429:
      return d.error === "too_many_pending"
        ? "Too many orders are awaiting approval. Approve or reject some, then try again."
        : "Too many requests. Wait a minute and try again.";
    case 503:
      return "Dispatch is at capacity right now. Wait a few seconds and try again.";
    default:
      return d.correlation_id
        ? `Server error. Reference ${d.correlation_id}.`
        : `Server error (HTTP ${res.status}). Try again shortly.`;
  }
}
