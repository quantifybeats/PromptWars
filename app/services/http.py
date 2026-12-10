"""The one outbound HTTP client: host allowlist (SSRF), timeout, bounded retries, metrics, redaction.

Every live adapter (Open-Meteo, openrouteservice) goes through :class:`OutboundHttp`, which wraps a
single pooled ``httpx.AsyncClient``. Redirects are never followed, so a response cannot bounce a
request to a host outside the allowlist.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, overload
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.config import Settings
from app.services.metrics import Metrics, Outcome

log = logging.getLogger(__name__)

SENSITIVE_NAMES = frozenset(
    {"authorization", "proxy-authorization", "x-goog-api-key", "key", "apikey", "api_key", "token"}
)
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_MASK = "***"


class HostNotAllowedError(ValueError):
    """The URL's host is not on the outbound allowlist (or the URL is not plain https)."""


class UpstreamError(RuntimeError):
    """An upstream call failed after retries. The message never contains credentials."""

    def __init__(self, service: str, status: int | None, detail: str) -> None:
        super().__init__(f"{service}: {detail}")
        self.service = service
        self.status = status
        self.detail = detail


@overload
def redact_url_or_headers(value: str) -> str: ...
@overload
def redact_url_or_headers(value: Mapping[str, str]) -> dict[str, str]: ...
def redact_url_or_headers(value: str | Mapping[str, str]) -> str | dict[str, str]:
    """Mask credentials: sensitive query parameters/userinfo of a URL, or sensitive header values."""
    if not isinstance(value, str):
        return {k: (_MASK if k.lower() in SENSITIVE_NAMES else v) for k, v in value.items()}
    parts = urlsplit(value)
    netloc = parts.netloc.rsplit("@", 1)[-1]
    query = urlencode(
        [(k, _MASK if k.lower() in SENSITIVE_NAMES else v) for k, v in parse_qsl(parts.query, True)],
        safe=",*",
    )
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def _retryable(status: int) -> bool:
    return status == 429 or status >= 500


class OutboundHttp:
    """Allowlisted, retried, metered HTTP client shared by all live adapters."""

    def __init__(
        self,
        settings: Settings,
        metrics: Metrics,
        *,
        rng: random.Random,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        transport: httpx.AsyncBaseTransport | None = None,
        base_backoff_s: float = 0.5,
        max_backoff_s: float = 8.0,
    ) -> None:
        self._allowed = settings.outbound_host_allowlist
        self._retries = settings.http_max_retries
        self._metrics = metrics
        self._rng = rng
        self._sleep = sleep
        self._base = base_backoff_s
        self._cap = max_backoff_s
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.http_timeout_seconds),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": "ReliefSwarm/0.1"},
        )

    def _checked_url(self, url: str) -> httpx.URL:
        parsed = httpx.URL(url)
        netloc = parsed.host if parsed.port is None else f"{parsed.host}:{parsed.port}"
        if parsed.scheme != "https" or parsed.userinfo or netloc not in self._allowed:
            raise HostNotAllowedError(f"outbound host not allowed: {netloc or '?'}")
        return parsed

    def backoff(self, attempt: int) -> float:
        """Full-jitter exponential backoff: uniform in ``[0, min(cap, base * 2**attempt)]``."""
        return self._rng.uniform(0.0, min(self._cap, self._base * 2**attempt))

    async def request(
        self,
        service: str,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
        before_attempt: Callable[[], Awaitable[None]] | None = None,
    ) -> httpx.Response:
        """Send a request, retrying 429/5xx/timeouts/transport errors up to ``http_max_retries`` times.

        ``before_attempt`` runs before every attempt (e.g. to take a rate-limit token); whatever it
        raises propagates unchanged. Raises :class:`HostNotAllowedError` before any I/O for a URL
        outside the allowlist, and :class:`UpstreamError` when the call ultimately fails.
        """
        target = self._checked_url(url)
        shown = redact_url_or_headers(str(target))
        attempt = 0
        while True:
            if before_attempt is not None:
                await before_attempt()
            status: int | None = None
            try:
                resp = await self._client.request(method, target, params=params, json=json, headers=headers)
            except httpx.TimeoutException:
                detail, retry = "timeout", True
            except httpx.TransportError as exc:
                detail, retry = f"transport error ({type(exc).__name__})", True
            else:
                if resp.is_success and len(resp.content) <= MAX_RESPONSE_BYTES:
                    self._metrics.incr(service, Outcome.OK)
                    return resp
                status = resp.status_code
                detail = f"HTTP {status}" if not resp.is_success else "response too large"
                retry = _retryable(status)
            self._metrics.incr(service, Outcome.ERROR)
            log.warning(
                "outbound %s %s %s failed: %s (attempt %d)", service, method, shown, detail, attempt + 1
            )
            if not retry or attempt >= self._retries:
                raise UpstreamError(service, status, detail)
            await self._sleep(self.backoff(attempt))
            attempt += 1

    async def aclose(self) -> None:
        """Close the pooled connections (call on application shutdown)."""
        await self._client.aclose()
