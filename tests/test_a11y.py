"""Accessibility checks in a real browser: axe-core (WCAG 2.2 AA tags) + keyboard-only flows.

Marked ``a11y`` and deselected by default (needs a Playwright browser):

    uv run playwright install chromium && uv run pytest -m a11y

Runs fully offline: the real app is served in-process by uvicorn on 127.0.0.1, and every
other request (Leaflet CDN, map tiles) is aborted, so the page must degrade gracefully to
its data tables. The console is the built React page (``web/dist`` by default; set
``RS_WEB_DIST`` to test another build, e.g. ``web/dist-console``).
"""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import pytest
import uvicorn
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Browser, Page, Route, expect, sync_playwright

from app.config import Settings

pytestmark = pytest.mark.a11y

HOST = "127.0.0.1"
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
}
UI_TIMEOUT_MS = 20_000
ROOT = Path(__file__).resolve().parent.parent
# Steps of the ADK workflow that every dispatch runs (app/agents), as listed in agent_trace.
ADK_STEPS = ("weather_hazard_agent", "fleet_agent", "inventory_agent", "plan_allocation", "routing_agent")


# --- fixtures ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def app_url() -> Iterator[str]:
    """Serve the real app (simulation mode) from a background thread on a free port."""
    from app.api import create_app  # noqa: PLC0415 - lazy: the default (non-a11y) suite never needs it

    # Limit 0 => every order needs a human, so the keyboard flow always has one to approve.
    web_dist = ROOT / os.environ.get("RS_WEB_DIST", "web/dist")
    if not (web_dist / "console.html").is_file():
        pytest.fail(f"frontend not built: {web_dist} (cd web && npm ci && npm run build)")
    app = create_app(Settings(simulation_mode=True, auto_approve_max_units=0), web_dist=web_dist)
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
    """Only the app under test is reachable; CDN and tile requests fail like an offline network."""
    if urlsplit(route.request.url).hostname == HOST:
        route.continue_()
    else:
        route.abort("internetdisconnected")


@pytest.fixture
def ui(chromium: Browser, app_url: str) -> Iterator[Page]:
    context = chromium.new_context(base_url=app_url, reduced_motion="reduce")
    context.route("**/*", _offline)
    page = context.new_page()
    page.goto("/console")
    expect(page.locator("main")).to_have_attribute("data-state", "loaded", timeout=UI_TIMEOUT_MS)
    yield page
    context.close()


# --- helpers ---------------------------------------------------------------------------------------


def assert_no_blocking_violations(page: Page) -> None:
    results = Axe().run(page, options=AXE_OPTIONS)
    blocking = [v for v in results.response["violations"] if v["impact"] in BLOCKING_IMPACTS]
    assert not blocking, results.generate_report()


def tab_until(page: Page, predicate: str, limit: int = 80) -> None:
    """Press Tab (keyboard only) until ``predicate(document.activeElement)`` is true."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        if page.evaluate(f"({predicate})(document.activeElement)"):
            return
    pytest.fail(f"keyboard focus never reached: {predicate}")


def seed_pending_order(page: Page) -> str:
    """Create an order awaiting approval through the API (auto-approve limit is 0 here)."""
    res = page.request.post(
        "/api/requests",
        data={"location": {"lat": 20.33, "lng": 85.84}, "items": {"FOOD": 50}, "priority": "HIGH"},
        headers={"Idempotency-Key": uuid.uuid4().hex},
    )
    assert res.ok, res.text()
    return str(next(o["id"] for o in res.json()["orders"] if o["status"] == "PENDING_HUMAN_APPROVAL"))


def reload_loaded(page: Page) -> None:
    page.reload()
    expect(page.locator("main")).to_have_attribute("data-state", "loaded", timeout=UI_TIMEOUT_MS)


# --- tests -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_axe_has_no_serious_or_critical_violations(ui: Page, scheme: Literal["light", "dark"]) -> None:
    ui.emulate_media(color_scheme=scheme)
    assert_no_blocking_violations(ui)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_axe_with_pending_orders_and_decision_buttons(ui: Page, scheme: Literal["light", "dark"]) -> None:
    order_id = seed_pending_order(ui)
    reload_loaded(ui)
    expect(ui.get_by_role("button", name=f"Approve order {order_id}")).to_be_visible()
    expect(ui.get_by_role("button", name=f"Reject order {order_id}")).to_be_visible()
    expect(ui.locator("#review-link")).to_be_visible()
    ui.emulate_media(color_scheme=scheme)
    assert_no_blocking_violations(ui)


def test_focus_moves_to_row_header_when_focused_button_disappears(ui: Page) -> None:
    order_id = seed_pending_order(ui)
    reload_loaded(ui)
    tab_until(ui, f"el => el.getAttribute('aria-label') === 'Approve order {order_id}'")
    # Another operator decides; then the page refreshes exactly as a poll would.
    assert ui.request.post(f"/api/orders/{order_id}/approve").ok
    ui.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(ui.locator(f'#orders-table th[data-order-id="{order_id}"]')).to_be_focused(timeout=UI_TIMEOUT_MS)
    assert ui.evaluate("document.activeElement !== document.body")


def test_landmarks_and_single_h1(ui: Page) -> None:
    for role in ("banner", "navigation", "main", "contentinfo"):
        expect(ui.get_by_role(role)).to_have_count(1)
    expect(ui.locator("h1")).to_have_count(1)


def test_attribution_links_are_visible(ui: Page) -> None:
    attribution = ui.locator(".attribution")
    for name, href in ATTRIBUTION.items():
        link = attribution.get_by_role("link", name=name)
        expect(link).to_be_visible()
        expect(link).to_have_attribute("href", href)


def test_skip_link_is_first_focusable_and_moves_focus(ui: Page) -> None:
    ui.keyboard.press("Tab")
    expect(ui.locator(":focus")).to_have_text("Skip to main content")
    ui.keyboard.press("Enter")
    expect(ui.locator("main")).to_be_focused()


def test_page_degrades_to_tables_without_leaflet(ui: Page) -> None:
    expect(ui.locator("#map-fallback")).to_be_visible()
    for map_only in ("#map", "#map-help", ".skip-map", ".legend"):
        expect(ui.locator(map_only)).to_be_hidden()
    expect(ui.locator("#vehicles-table tbody tr").first).to_be_visible()
    for table in ("orders", "vehicles", "hazards", "depots"):
        expect(ui.locator(f"#{table}-table caption")).to_be_visible()


SCROLL_REGIONS_MATCH_OVERFLOW = """() => [...document.querySelectorAll('.table-wrap')].every(w =>
    (w.scrollWidth > w.clientWidth + 1) === (w.getAttribute('tabindex') === '0' && w.role === 'region'))"""


def test_reflows_at_320_css_pixels(ui: Page) -> None:
    assert ui.evaluate(SCROLL_REGIONS_MATCH_OVERFLOW)  # wide: no needless tab stops
    ui.set_viewport_size({"width": 320, "height": 800})
    assert ui.evaluate("document.documentElement.scrollWidth") <= 320
    ui.wait_for_function(SCROLL_REGIONS_MATCH_OVERFLOW)  # narrow: overflowing tables become regions
    assert ui.locator(".table-wrap[role=region]").count() > 0
    assert_no_blocking_violations(ui)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_client_validation_errors_are_linked_to_fields(ui: Page, scheme: Literal["light", "dark"]) -> None:
    ui.emulate_media(color_scheme=scheme)
    tab_until(ui, "el => el.id === 'submit-btn'")
    ui.keyboard.press("Enter")
    expect(ui.locator("#error-summary")).to_be_focused()
    lat = ui.locator("#f-lat")
    expect(lat).to_have_attribute("aria-invalid", "true")
    expect(lat).to_have_attribute("aria-describedby", re.compile(r"(^| )f-lat-error( |$)"))
    expect(ui.locator("#f-lat-error")).to_be_visible()
    assert_no_blocking_violations(ui)


def test_keyboard_only_request_and_approval(ui: Page) -> None:
    before = ui.evaluate(
        "[...document.querySelectorAll('#orders-table th[data-order-id]')].map(t => t.textContent)"
    )
    tab_until(ui, "el => el.id === 'f-lat'")
    ui.keyboard.type("20.33")
    tab_until(ui, "el => el.id === 'f-lng'")
    ui.keyboard.type("85.84")
    tab_until(ui, "el => el.id === 'f-item-WATER'")
    ui.keyboard.type("600")
    ui.keyboard.press("Enter")  # implicit form submission

    live = ui.locator("#live-status")
    expect(live).to_contain_text("awaiting approval", timeout=UI_TIMEOUT_MS)

    # Keyboard only: Tab to the Approve button of an order created by THIS request.
    tab_until(
        ui,
        f"el => (el.getAttribute('aria-label') || '').startsWith('Approve order ') "
        f"&& !{json.dumps(before)}.includes(el.dataset.id)",
    )
    label = ui.evaluate("document.activeElement.getAttribute('aria-label')")
    order_id = label.removeprefix("Approve order ")
    ui.keyboard.press("Enter")

    expect(live).to_contain_text(f"Order {order_id} approved", timeout=UI_TIMEOUT_MS)
    expect(ui.locator(f'#orders-table th[data-order-id="{order_id}"]')).to_be_focused()
    assert_no_blocking_violations(ui)


def test_unparseable_number_is_an_error_not_blank(ui: Page) -> None:
    tab_until(ui, "el => el.id === 'f-item-WATER'")
    ui.keyboard.type("1e")  # Chromium keeps the text but reports validity.badInput
    assert ui.evaluate("document.activeElement.validity.badInput")
    ui.keyboard.press("Enter")
    expect(ui.locator("#f-item-WATER")).to_have_attribute("aria-invalid", "true")
    expect(ui.locator("#f-item-WATER-error")).to_contain_text("whole number")


def test_pause_toggle_exposes_state_and_shows_it(ui: Page) -> None:
    pause = ui.get_by_role("button", name="Pause live updates", exact=True)
    tab_until(ui, "el => el.id === 'pause-btn'")
    ui.keyboard.press("Enter")
    expect(pause).to_have_attribute("aria-pressed", "true")
    expect(ui.locator("#last-updated")).to_contain_text("Live updates paused")
    assert "paused" in ui.evaluate("getComputedStyle(document.activeElement, '::after').content")
    ui.keyboard.press("Enter")
    expect(pause).to_have_attribute("aria-pressed", "false")
    expect(ui.locator("#last-updated")).to_contain_text("Live updates on")


def test_agent_trace_lists_adk_steps_after_submit(ui: Page) -> None:
    """The latest dispatch shows its real agent_trace in a disclosure with aria-expanded."""
    ui.locator("#f-lat").fill("20.33")
    ui.locator("#f-lng").fill("85.84")
    ui.locator("#f-item-FOOD").fill("40")
    ui.locator("#submit-btn").click()
    expect(ui.locator("#live-status")).to_contain_text("planned", timeout=UI_TIMEOUT_MS)

    rationale = ui.locator("#rationale")
    expect(rationale).to_be_visible()
    expect(ui.locator("#rationale-source")).to_have_text(
        re.compile(r"^(AI-generated summary|Template explanation)$")
    )
    disclosure = rationale.get_by_role("button", name=re.compile(r"^Agent trace"))
    expect(disclosure).to_have_attribute("aria-expanded", "true")
    steps = ui.locator(f"#{disclosure.get_attribute('aria-controls')} > li")
    for name in ADK_STEPS:
        expect(steps.filter(has=ui.get_by_text(name, exact=True))).to_have_count(1)

    disclosure.focus()
    ui.keyboard.press("Enter")
    expect(disclosure).to_have_attribute("aria-expanded", "false")
    expect(steps).to_have_count(0)
    ui.keyboard.press("Enter")
    expect(disclosure).to_have_attribute("aria-expanded", "true")
    assert_no_blocking_violations(ui)
