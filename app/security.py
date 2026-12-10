"""HTTP security layer: one pure-ASGI middleware + helpers.

Per request it:
* assigns a correlation ID (echoed as ``X-Request-ID``) and a CSP nonce;
* rejects bodies over ``MAX_BODY_BYTES`` with 413 (Content-Length and streamed bodies);
* rate-limits POSTs per client with a token bucket -> 429 (per instance on Cloud Run);
* adds CSP (nonce; tile host and Leaflet CDN derived from config), Referrer-Policy,
  nosniff, frame-ancestors/X-Frame-Options, Permissions-Policy, COOP, HSTS (opt-in),
  and cache headers (no-store for pages and the API, immutable hashed assets);
* writes one structured JSON access-log line (no bodies, no query strings, no keys).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import secrets
import time
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings
from app.services.ratelimit import KeyedRateLimiter

log = logging.getLogger("reliefswarm.http")

_KEYED_SECRET = re.compile(
    r"(?i)(authorization|x-operator-token|api[_-]?key|key|token)"
    r"([\"']?\s*[:=]\s*[\"']?)(?:(?:bearer|basic)\s+)?([^\s\"'&,]+)"
)
_GOOGLE_KEY = re.compile(r"AIza[0-9A-Za-z_\-]{20,}")
_known_secrets: tuple[str, ...] = ()


def redact(text: str) -> str:
    """Mask credentials before they reach a log line: configured secret values verbatim,
    ``key=...`` / ``Authorization: [Bearer] ...`` shapes, and Google API key patterns."""
    for secret in _known_secrets:
        text = text.replace(secret, "[REDACTED]")
    text = _KEYED_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    return _GOOGLE_KEY.sub("[REDACTED]", text)


class JsonFormatter(logging.Formatter):
    """One JSON object per line: what Cloud Run forwards to Cloud Logging as structured logs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "severity": record.levelname,
            "message": redact(record.getMessage()),
            "logger": record.name,
        }
        for key in ("correlation_id", "method", "path", "status", "duration_ms"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        trace = getattr(record, "trace", None)
        if trace:
            payload[CLOUD_TRACE_FIELD] = trace  # groups log lines under the request in Cloud Logging
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload)


CLOUD_TRACE_FIELD = "logging.googleapis.com/trace"
_TRACE_ID = re.compile(r"^[0-9a-f]{32}$")


def cloud_trace(scope: Scope, project: str | None) -> str | None:
    """``projects/P/traces/T`` from Cloud Run's ``X-Cloud-Trace-Context: T/SPAN;o=1`` header."""
    if not project:
        return None
    for name, value in scope.get("headers", []):
        if name == b"x-cloud-trace-context":
            trace_id = bytes(value).decode("latin-1").split("/", 1)[0].lower()
            if _TRACE_ID.fullmatch(trace_id):
                return f"projects/{project}/traces/{trace_id}"
    return None


def configure_logging(level: str, secrets_to_mask: tuple[str, ...] = ()) -> None:
    global _known_secrets  # noqa: PLW0603 - process-wide log redaction list, set once at startup
    _known_secrets = tuple(sorted(secrets_to_mask, key=len, reverse=True))
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    # Replace only our own handler (idempotent across app instances; leaves test/log capture intact).
    root.handlers[:] = [h for h in root.handlers if not isinstance(h.formatter, JsonFormatter)] + [handler]
    root.setLevel(level)


def content_security_policy(settings: Settings, nonce: str) -> str:
    cdn = settings.leaflet_csp_source
    directives = [
        "default-src 'self'",
        f"script-src 'self' 'nonce-{nonce}' {cdn}",
        f"style-src 'self' {cdn}",
        f"img-src 'self' data: https://{settings.tile_host}",
        "connect-src 'self'",
        "font-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
    if settings.enable_hsts:
        directives.append("upgrade-insecure-requests")
    return "; ".join(directives)


def client_ip(scope: Scope) -> str:
    """The peer address as resolved by uvicorn ``--proxy-headers`` (it trusts only the
    ``FORWARDED_ALLOW_IPS`` front end and takes the first untrusted hop from the right).
    The app never parses ``X-Forwarded-For`` itself, so the two layers cannot disagree."""
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


def path_is_api(path: str) -> bool:
    return path.startswith("/api/")


def rate_key(ip: str) -> str:
    """IPv6 clients are keyed by their /64 (one subscriber usually owns the whole /64)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip[:64]
    if addr.version == 6:
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


class _BodyTooLargeError(Exception):
    pass


async def _send_json(
    send: Send, status: int, body: dict[str, Any], headers: list[tuple[bytes, bytes]]
) -> None:
    raw = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(raw)).encode()),
                *headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": raw})


class SecurityMiddleware:
    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self.write_limiter = KeyedRateLimiter(
            per_minute=settings.rate_limit_per_minute, burst=settings.rate_limit_burst
        )
        reads = settings.read_rate_limit_per_minute
        self.read_limiter = KeyedRateLimiter(per_minute=reads, burst=max(10, reads // 4))

    def _headers(self, path: str, nonce: str, correlation_id: str) -> list[tuple[bytes, bytes]]:
        h = [
            (b"content-security-policy", content_security_policy(self.settings, nonce).encode()),
            (b"referrer-policy", b"strict-origin-when-cross-origin"),
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"permissions-policy", b"geolocation=(), camera=(), microphone=(), payment=(), usb=()"),
            (b"cross-origin-opener-policy", b"same-origin"),
            (b"cross-origin-resource-policy", b"same-origin"),
            (b"x-request-id", correlation_id.encode()),
        ]
        if self.settings.enable_hsts:
            h.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
        if path.startswith("/assets/"):
            # Vite names every bundle by its content hash: a changed file is a new URL.
            h.append((b"cache-control", b"public, max-age=31536000, immutable"))
        elif path.startswith("/api/") or path in ("/", "/console"):
            h.append((b"cache-control", b"no-store"))
        return h

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        nonce = secrets.token_urlsafe(16)
        correlation_id = secrets.token_hex(8)
        scope.setdefault("state", {})
        scope["state"]["csp_nonce"] = nonce
        scope["state"]["correlation_id"] = correlation_id
        path: str = scope["path"]
        extra = self._headers(path, nonce, correlation_id)
        trace = cloud_trace(scope, self.settings.gcp_project)
        status_holder: dict[str, Any] = {"status": 500, "started": False, "trace": trace}

        async def send_wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                status_holder["started"] = True
                existing = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = [
                    *message.get("headers", []),
                    *(h for h in extra if h[0] not in existing),
                ]
            await send(message)

        try:
            await self._dispatch(scope, receive, send_wrapped, status_holder)
        finally:
            log.info(
                "request",
                extra={
                    "correlation_id": correlation_id,
                    "method": scope["method"],
                    "path": path[:200],
                    "status": status_holder["status"],
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    "trace": trace,
                },
            )

    async def _dispatch(self, scope: Scope, receive: Receive, send: Send, state: dict[str, Any]) -> None:
        limit = self.settings.max_body_bytes
        for name, value in scope.get("headers", []):
            if name == b"content-length" and value.isdigit() and int(value) > limit:
                await _send_json(send, 413, {"error": "payload_too_large"}, [])
                return
        key = rate_key(client_ip(scope))
        limiter = self.write_limiter if scope["method"] == "POST" else self.read_limiter
        if path_is_api(scope["path"]) and not limiter.allow(key):
            await _send_json(send, 429, {"error": "rate_limited"}, [(b"retry-after", b"60")])
            return

        received = 0

        async def receive_limited() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLargeError
            return message

        try:
            await self.app(scope, receive_limited, send)
        except _BodyTooLargeError:
            await _send_json(send, 413, {"error": "payload_too_large"}, [])
        except Exception:
            # Details stay server-side; the client gets a generic body + the correlation ID.
            cid = scope["state"]["correlation_id"]
            log.exception("unhandled error", extra={"correlation_id": cid, "trace": state.get("trace")})
            if not state["started"]:
                await _send_json(send, 500, {"error": "internal_error", "correlation_id": cid}, [])
