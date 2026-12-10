"""Accessibility and behaviour checks for the public landing page (``/``) in a real browser.

Marked ``a11y`` and deselected by default (needs a Playwright browser and a built frontend):

    cd web && npm run build && cd .. && uv run pytest tests/test_a11y_landing.py -m a11y

``RS_WEB_DIST`` points at another build directory (e.g. ``web/dist-landing``). Fully offline:
the app is served in-process by uvicorn on 127.0.0.1 and every other request is aborted.
"""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import pytest
import uvicorn
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Browser, BrowserContext, Page, Route, expect, sync_playwright

from app.config import Settings

pytestmark = pytest.mark.a11y

HOST = "127.0.0.1"
WEB_DIST = Path(os.environ.get("RS_WEB_DIST", "web/dist"))
BLOCKING_IMPACTS = frozenset({"serious", "critical"})
AXE_OPTIONS = {
    "runOnly": {
        "type": "tag",
        "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"],
    },
    "resultTypes": ["violations"],
}
ATTRIBUTION = {
    "© OpenStreetMap contributors": "https://www.openstreetmap.org/copyright",
    "Weather data by Open-Meteo.com": "https://open-meteo.com/",
    "Routing by openrouteservice": "https://openrouteservice.org/",
    "Motion components: amicro (MIT)": "https://github.com/Subhan-code/Amicro--Micro-transitions-",
}
UI_TIMEOUT_MS = 20_000
Scheme = Literal["light", "dark"]


# --- fixtures ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def app_url() -> Iterator[str]:
    """Serve the real app (simulation mode) with the landing build from a background thread."""
    from app.api import create_app  # noqa: PLC0415 - lazy: the default (non-a11y) suite never needs it

    if not (WEB_DIST / "index.html").is_file():
        pytest.skip(f"frontend not built at {WEB_DIST}")
    app = create_app(Settings(simulation_mode=True), web_dist=WEB_DIST)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind((HOST, 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            pytest.fail("uvicorn did not start")
        time.sleep(0.05)
    yield f"http://{HOST}:{port}"
    server.should_exit = True
    thread.join(timeout=10)
    sock.close()


@pytest.fixture(scope="module")
def chromium() -> Iterator[Browser]:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        yield browser
        browser.close()


def _offline(route: Route) -> None:
    """Only the app under test is reachable."""
    if urlsplit(route.request.url).hostname == HOST:
        route.continue_()
    else:
        route.abort("internetdisconnected")


def _open(chromium: Browser, app_url: str, **context: Any) -> tuple[BrowserContext, Page]:
    ctx = chromium.new_context(base_url=app_url, locale="en-US", **context)
    ctx.route("**/*", _offline)
    page = ctx.new_page()
    page.goto("/")
    expect(page.locator("#live")).to_have_attribute("data-state", "loaded", timeout=UI_TIMEOUT_MS)
    return ctx, page


@pytest.fixture
def ui(chromium: Browser, app_url: str) -> Iterator[Page]:
    ctx, page = _open(chromium, app_url, reduced_motion="reduce")
    yield page
    ctx.close()


# --- helpers ---------------------------------------------------------------------------------------


def assert_no_blocking_violations(page: Page) -> None:
    results = Axe().run(page, options=AXE_OPTIONS)
    blocking = [v for v in results.response["violations"] if v["impact"] in BLOCKING_IMPACTS]
    assert not blocking, results.generate_report()


# --- tests -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 320])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_axe_has_no_serious_or_critical_violations(ui: Page, scheme: Scheme, width: int) -> None:
    ui.emulate_media(color_scheme=scheme)
    ui.set_viewport_size({"width": width, "height": 900})
    assert ui.evaluate("document.documentElement.scrollWidth") <= width
    assert_no_blocking_violations(ui)


def test_landmarks_and_single_h1(ui: Page) -> None:
    for role in ("banner", "main", "contentinfo"):
        expect(ui.get_by_role(role)).to_have_count(1)
    expect(ui.get_by_role("navigation", name="Primary")).to_be_visible()
    expect(ui.locator("h1")).to_have_count(1)
    expect(ui.get_by_role("heading", level=1)).to_have_accessible_name("Agentic relief dispatch")


def test_skip_link_is_first_focusable_and_moves_focus(ui: Page) -> None:
    ui.keyboard.press("Tab")
    expect(ui.locator(":focus")).to_have_text("Skip to main content")
    ui.keyboard.press("Enter")
    expect(ui.locator("main")).to_be_focused()


def test_hero_call_to_action_opens_the_console(ui: Page) -> None:
    main = ui.get_by_role("main")
    expect(main.get_by_role("link", name="Open console").first).to_have_attribute("href", "/console")
    expect(main.get_by_role("link", name="How it works").first).to_have_attribute("href", "#how")


def test_mobile_menu_is_a_keyboard_operable_disclosure(ui: Page) -> None:
    ui.set_viewport_size({"width": 320, "height": 800})
    toggle = ui.get_by_role("button", name="Menu")
    nav = ui.get_by_role("navigation", name="Primary")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(nav).to_be_hidden()
    toggle.focus()
    ui.keyboard.press("Enter")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(nav.get_by_role("link", name="Agents")).to_be_visible()
    ui.keyboard.press("Escape")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(toggle).to_be_focused()


def test_live_preview_shows_numbers_from_the_api(ui: Page) -> None:
    state = ui.request.get("/api/state").json()
    vehicles = state["vehicles"]
    expected = {
        "en-route": sum(v["status"] == "EN_ROUTE" for v in vehicles),
        "awaiting": sum(o["status"] == "PENDING_HUMAN_APPROVAL" for o in state["orders"]),
        "stock": sum(sum(d["stock"].values()) for d in state["depots"]),
    }
    preview = ui.locator("#live")
    for metric, value in expected.items():
        expect(preview.locator(f'[data-metric="{metric}"]')).to_have_text(f"{value:,}")
    expect(preview).to_contain_text(f"of {len(vehicles)}")
    expect(preview.get_by_role("row", name=vehicles[0]["name"])).to_be_visible()
    expect(preview.get_by_text(state["depots"][0]["name"])).to_be_visible()


def test_safety_figures_come_from_the_page_config(ui: Page) -> None:
    config = ui.request.get("/api/config").json()
    safety = ui.locator("#safety")
    expect(safety).to_contain_text(f"{config['autoApproveMaxUnits']:,}units")
    expect(safety).to_contain_text(f"{config['maxLlmCallsPerRequest']}LLM call")
    expect(safety.get_by_role("table", name="Stock on hand by item, across all depots")).to_be_attached()


def test_reduced_motion_renders_everything_in_its_final_state(ui: Page) -> None:
    # Nothing animates on load or on scroll: no running animations, every revealed block opaque.
    ui.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    ui.wait_for_timeout(300)
    running = "document.getAnimations().filter(a => a.playState === 'running').length"
    assert ui.evaluate(running) == 0
    for selector in ("h1 [aria-hidden=true] span span", "#safety h2", "#cta-title"):
        el = ui.locator(selector).first
        assert el.evaluate("e => getComputedStyle(e).opacity") == "1"
        assert el.evaluate("e => getComputedStyle(e).transform") in ("none", "matrix(1, 0, 0, 1, 0, 0)")


def test_attribution_and_simulation_note(ui: Page) -> None:
    attribution = ui.locator(".attribution")
    for name, href in ATTRIBUTION.items():
        link = attribution.get_by_role("link", name=name)
        expect(link).to_be_visible()
        expect(link).to_have_attribute("href", href)
    note = "Simulation mode: synthetic stock, fleet and weather"
    expect(ui.get_by_role("contentinfo")).to_contain_text(note)


def test_preview_polls_only_while_the_tab_is_visible(chromium: Browser, app_url: str) -> None:
    ctx, page = _open(chromium, app_url, reduced_motion="reduce")
    try:
        polls: list[str] = []
        page.on("request", lambda r: polls.append(r.url) if r.url.endswith("/api/state") else None)
        page.evaluate("""() => {
            Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        page.wait_for_timeout(11_000)  # > pollMs (10 s): a visible tab would have polled by now
        assert polls == []
        page.evaluate("""() => {
            Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        page.wait_for_timeout(500)
        assert len(polls) == 1  # refreshed at once on return
    finally:
        ctx.close()
