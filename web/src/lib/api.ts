// Fetch wrapper for the JSON API (same origin; CSP connect-src 'self').
const TIMEOUT_MS = 20000;

export interface ApiResult<T = unknown> {
  ok: boolean;
  status: number; // 0 = network failure or timeout
  data: T | null;
  headers?: Headers;
}

/** Never throws for HTTP errors: resolves to {ok, status, data}. */
export async function api<T = unknown>(
  path: string,
  { method = "GET", body, headers = {} }: { method?: string; body?: unknown; headers?: Record<string, string> } = {},
): Promise<ApiResult<T>> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  try {
    const res = await fetch(path, {
      method,
      headers: {
        Accept: "application/json",
        ...(method !== "GET" ? { "Content-Type": "application/json" } : {}),
        ...headers,
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
      cache: "no-store",
      signal: ctrl.signal,
    });
    let data: T | null = null;
    try {
      data = (await res.json()) as T;
    } catch {
      data = null;
    }
    return { ok: res.ok, status: res.status, data, headers: res.headers };
  } catch {
    return { ok: false, status: 0, data: null };
  } finally {
    clearTimeout(timer);
  }
}

/** Idempotency key (randomUUID needs a secure context; else getRandomValues). */
export function newIdempotencyKey(): string {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

interface ErrorBody { error?: string; message?: string; correlation_id?: string }

/** Readable error (no internals; keeps the correlation id). */
export function errorMessage(res: ApiResult): string {
  const d = (res.data ?? {}) as ErrorBody;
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
      return d.correlation_id ? `Server error. Reference ${d.correlation_id}.` : `Server error (HTTP ${res.status}). Try again shortly.`;
  }
}
