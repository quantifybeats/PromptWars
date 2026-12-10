"""HTTP security layer: one pure-ASGI middleware + helpers.

Per request it:
* assigns a correlation ID (echoed as ``X-Request-ID``) and a CSP nonce;
* rejects bodies over ``MAX_BODY_BYTES`` with 413 (Content-Length and streamed bodies);
* rate-limits POSTs per client with a token bucket -> 429 (per instance on Cloud Run);
* adds CSP (nonce; tile host and Leaflet CDN derived from config), Referrer-Policy,
  nosniff, frame-ancestors/X-Frame-Options, Permissions-Policy, COOP, HSTS (opt-in),
  and cache headers (no-store for the API, cacheable static assets);
* writes one structured JSON access-log line (no bodies, no query strings, no keys).
"""

from __future__ import annotations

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

_SECRET_PATTERNS = (
    re.compile(
        r"(?i)(authorization|x-operator-token|api[_-]?key|key|token)([\"']?\s*[:=]\s*[\"']?)([^\s\"'&,]+)"
    ),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
)


def redact(text: str) -> str:
    """Mask anything that looks like a credential before it reaches a log line."""
    text = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    return _SECRET_PATTERNS[1].sub("[REDACTED]", text)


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
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    # Replace only our own handler (idempotent across app instances; leaves test/log capture intact).
    root.handlers[:] = [h for h in root.handlers if not isinstance(h.formatter, JsonFormatter)] + [handler]
    root.setLevel(level)


def content_security_policy(settings: Settings, nonce: str) -> str:
    cdn = settings.leaflet_cdn_origin
    return "; ".join(
        [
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
    )


def client_ip(scope: Scope, trust_proxy: bool) -> str:
    if trust_proxy:
        for name, value in scope.get("headers", []):
            if name == b"x-forwarded-for":
                # Right-most hop is appended by the trusted front end; earlier hops are client-supplied.
                hops = bytes(value).decode("latin-1").split(",")
                return hops[-1].strip()[:64]
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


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
        self.limiter = KeyedRateLimiter(
            per_minute=settings.rate_limit_per_minute, burst=settings.rate_limit_burst
        )

    def _headers(self, path: str, nonce: str, correlation_id: str) -> list[tuple[bytes, bytes]]:
        h = [
            (b"content-security-policy", content_security_policy(self.settings, nonce).encode()),
            (b"referrer-policy", b"strict-origin-when-cross-origin"),
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"permissions-policy", b"geolocation=(), camera=(), microphone=(), payment=(), usb=()"),
            (b"cross-origin-opener-policy", b"same-origin"),
            (b"x-request-id", correlation_id.encode()),
        ]
        if self.settings.enable_hsts:
            h.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
        if path.startswith("/static/"):
            h.append((b"cache-control", b"public, max-age=3600"))
        elif path.startswith("/api/") or path == "/":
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
        status_holder = {"status": 500, "started": False}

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
                    "path": path,
                    "status": status_holder["status"],
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )

    async def _dispatch(self, scope: Scope, receive: Receive, send: Send, state: dict[str, Any]) -> None:
        limit = self.settings.max_body_bytes
        for name, value in scope.get("headers", []):
            if name == b"content-length" and value.isdigit() and int(value) > limit:
                await _send_json(send, 413, {"error": "payload_too_large"}, [])
                return
        if scope["method"] == "POST" and not self.limiter.allow(
            client_ip(scope, self.settings.trust_proxy_headers)
        ):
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
            log.exception("unhandled error", extra={"correlation_id": cid})
            if not state["started"]:
                await _send_json(send, 500, {"error": "internal_error", "correlation_id": cid}, [])
