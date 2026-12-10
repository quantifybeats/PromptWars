"""Serve the built React pages (``web/dist``) with per-request CSP nonces and page config.

Vite writes ``index.html`` (landing) and ``console.html`` with a ``<!--rs:head-->`` marker. At
request time the marker becomes: a JSON config block (data, never executed) and, for the
console, the pinned Leaflet CSS/JS with SRI. Script tags carry the request's CSP nonce, so the
policy needs neither ``unsafe-inline`` nor hashes. Hashed bundles under ``/assets`` are cached as
immutable; the HTML itself is ``no-store``. If the frontend was not built, a short notice page is
served so the API and its tests still work without Node.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app.config import Settings

DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
MARKER = "<!--rs:head-->"
Page = Literal["landing", "console"]
_FILES: dict[Page, str] = {"landing": "index.html", "console": "console.html"}

_NOT_BUILT = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>ReliefSwarm</title></head><body><main><h1>ReliefSwarm</h1>
<p>The web frontend is not built. Run <code>npm ci &amp;&amp; npm run build</code> in
<code>web/</code>, or use the container image. The JSON API is available under /api.</p>
</main></body></html>"""


def page_config(settings: Settings) -> dict[str, Any]:
    """Public, non-secret settings the pages need (also served at ``GET /api/config``)."""
    s = settings
    return {
        "simulationMode": s.simulation_mode,
        "regionBounds": [[s.region_min_lat, s.region_min_lng], [s.region_max_lat, s.region_max_lng]],
        "tileUrl": s.map_tile_url,
        "operatorTokenRequired": not (s.simulation_mode and s.operator_token is None),
        "pollMs": 10_000,
        "autoApproveMaxUnits": s.auto_approve_max_units,
        "maxLlmCallsPerRequest": s.max_llm_calls_per_request,
    }


def _json_block(data: dict[str, Any], nonce: str) -> str:
    # "<" escaped so no value can close the element (</script>) or open a comment.
    body = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    return f'<script type="application/json" id="config" nonce="{html.escape(nonce)}">{body}</script>'


def head_tags(page: Page, settings: Settings, nonce: str) -> str:
    """What replaces the marker: config for both pages, pinned Leaflet for the console."""
    tags = [_json_block(page_config(settings), nonce)]
    if page == "console":
        base = html.escape(settings.leaflet_cdn_base.rstrip("/"))
        tags.append(
            f'<link rel="stylesheet" href="{base}/leaflet.css" '
            f'integrity="{html.escape(settings.leaflet_css_sri)}" crossorigin="anonymous">'
        )
        tags.append(
            f'<script src="{base}/leaflet.js" integrity="{html.escape(settings.leaflet_js_sri)}" '
            f'crossorigin="anonymous" defer nonce="{html.escape(nonce)}"></script>'
        )
    return "\n".join(tags)


@dataclass(frozen=True)
class WebPages:
    """Built HTML read once at startup (the files are immutable inside the image)."""

    shells: dict[Page, str]
    assets_dir: Path | None

    @classmethod
    def load(cls, dist: Path = DIST) -> WebPages:
        shells: dict[Page, str] = {}
        for page, name in _FILES.items():
            path = dist / name
            text = path.read_text(encoding="utf-8") if path.is_file() else ""
            shells[page] = text if MARKER in text else ""
        assets = dist / "assets"
        return cls(shells, assets if assets.is_dir() else None)

    def render(self, page: Page, settings: Settings, nonce: str) -> str:
        shell = self.shells[page]
        if not shell:
            return _NOT_BUILT
        return shell.replace(MARKER, head_tags(page, settings, nonce), 1)
