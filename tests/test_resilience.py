"""Concurrency, failure-path and live-monitoring behaviour (hostile-judge gaps)."""

from __future__ import annotations

import asyncio
import re
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

import app.agents.engine as engine_mod
from app.agents.engine import IdempotencyConflictError, SwarmEngine
from app.api import create_app
from app.config import Settings
from app.models import (
    LatLng,
    OrderStatus,
    Priority,
    ReliefRequestIn,
    SupplyItem,
    VehicleStatus,
)
from app.security import client_ip, cloud_trace
from app.services.audit_log import AuditLog
from app.services.protocols import ConflictError
from app.tools.audit import verify_chain
from app.wiring import build_simulation

DEST = LatLng(lat=19.95, lng=85.25)
TOKEN = "op-token-for-tests-0123456789abcdef"  # test value, >= 32 chars
ROOT = Path(__file__).resolve().parents[1]


def req(units: int = 100, item: SupplyItem = SupplyItem.WATER) -> ReliefRequestIn:
    return ReliefRequestIn(location=DEST, items={item: units}, priority=Priority.HIGH, deadline_hours=12)


def live_like(**overrides: object) -> tuple[SwarmEngine, object]:
    """Simulated services, but no explicit clock advance: behaves like the live engine."""
    _, deps = build_simulation(Settings(**overrides))  # type: ignore[arg-type]
    return SwarmEngine(deps), deps


def client(settings: Settings) -> httpx.AsyncClient:
    engine, deps = build_simulation(settings)
    app = create_app(settings, engine=engine, deps=deps)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


# --- concurrency ---------------------------------------------------------------------------------


async def test_concurrent_submits_never_oversell_stock() -> None:
    """Concurrent plans may see the same stock; losers are held for a human, never oversold."""
    engine, deps = build_simulation(Settings(auto_approve_max_units=10_000))
    before = sum(d.stock[SupplyItem.WATER] for d in await deps.repo.list_depots())
    results = await asyncio.gather(*(engine.submit(req(1200)) for _ in range(4)))  # 4800 > 3000
    orders = [o for r in results for o in r.orders]
    dispatched = sum(o.items.get(SupplyItem.WATER, 0) for o in orders if o.status is OrderStatus.DISPATCHED)
    after = sum(d.stock[SupplyItem.WATER] for d in await deps.repo.list_depots())
    assert all(d.stock[SupplyItem.WATER] >= 0 for d in await deps.repo.list_depots())
    assert dispatched <= before - after <= before
    raced = [o for o in orders if o.reason == "stock changed during planning"]
    assert raced, "the race must surface as held orders"
    assert all(o.status is OrderStatus.PENDING_HUMAN_APPROVAL for o in raced)


async def test_concurrent_same_idempotency_key_dispatches_once() -> None:
    engine, deps = build_simulation(Settings())
    a, b = await asyncio.gather(engine.submit(req(), "same-key-0001"), engine.submit(req(), "same-key-0001"))
    assert a.request.id == b.request.id
    assert len((await deps.repo.load_state()).orders) == len(a.orders)


async def test_idempotent_replay_after_result_eviction_is_a_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_mod, "_RESULT_CACHE", 1)
    engine, _ = build_simulation(Settings())
    await engine.submit(req(10), "key-number-one")
    await engine.submit(req(20), "key-number-two")  # evicts the first result
    with pytest.raises(IdempotencyConflictError, match="already processed"):
        await engine.submit(req(10), "key-number-one")


async def test_saturated_dispatch_capacity_returns_503() -> None:
    settings = Settings(max_concurrent_dispatches=1)
    engine, deps = build_simulation(settings)
    app = create_app(settings, engine=engine, deps=deps)
    await engine._slots.acquire()  # simulate one dispatch in flight
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(
            "/api/requests", json={"location": {"lat": 19.95, "lng": 85.25}, "items": {"WATER": 5}}
        )
    assert r.status_code == 503
    assert r.headers["retry-after"] == "5"


async def test_audit_append_retries_once_on_chain_conflict() -> None:
    _, deps = build_simulation(Settings())
    real_append = deps.repo.append_audit
    calls = {"n": 0}

    async def flaky(event: object) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConflictError("another instance appended first")
        await real_append(event)  # type: ignore[arg-type]

    deps.repo.append_audit = flaky  # type: ignore[method-assign]
    log = AuditLog(deps.repo, deps.clock)
    await log.record(actor="t", action="X", entity_id="E", inputs={}, outcome="OK", reason="r")
    assert calls["n"] == 2
    assert verify_chain(await deps.repo.list_audit(10)) is None


# --- live monitoring ------------------------------------------------------------------------------


async def test_live_monitor_is_throttled_and_moves_trucks_by_elapsed_time() -> None:
    engine, deps = live_like()
    order = (await engine.submit(req(100))).orders[0]
    first = await engine.maybe_monitor()
    assert first is not None  # first heartbeat: refresh hazards, 0 km travelled
    assert first.moved == 1
    assert await engine.maybe_monitor() is None  # throttled inside the interval
    start = next(v for v in await deps.repo.list_vehicles() if v.id == order.vehicle_id).location
    deps.clock.advance(timedelta(seconds=deps.settings.monitor_interval_seconds))  # type: ignore[attr-defined]
    assert await engine.maybe_monitor() is not None
    moved_to = next(v for v in await deps.repo.list_vehicles() if v.id == order.vehicle_id).location
    assert moved_to != start


async def test_simulation_engine_never_self_monitors() -> None:
    engine, _ = build_simulation(Settings())
    assert await engine.maybe_monitor() is None


async def test_stale_pending_orders_expire_and_release_stock() -> None:
    engine, deps = live_like()
    before = sum(d.stock[SupplyItem.WATER] for d in await deps.repo.list_depots())
    pending = (await engine.submit(req(600))).orders
    assert {o.status for o in pending} == {OrderStatus.PENDING_HUMAN_APPROVAL}
    deps.clock.advance(timedelta(hours=deps.settings.pending_ttl_hours + 1))  # type: ignore[attr-defined]
    await engine.tick()
    orders = {o.id: o for o in (await deps.repo.load_state()).orders}
    assert all(orders[o.id].status is OrderStatus.REJECTED for o in pending)
    assert sum(d.stock[SupplyItem.WATER] for d in await deps.repo.list_depots()) == before
    assert all(v.status is not VehicleStatus.HELD for v in await deps.repo.list_vehicles())
    assert "EXPIRED" in [e.action for e in await deps.repo.list_audit(50)]


async def test_agent_trace_records_each_adk_step() -> None:
    engine, _ = build_simulation(Settings())
    authors = [s.author for s in (await engine.submit(req())).agent_trace]
    assert set(authors[:3]) == {"weather_hazard_agent", "fleet_agent", "inventory_agent"}  # parallel
    assert authors[3:] == [
        "gather_join",
        "plan_allocation",
        "routing_agent",
        "commit_orders",
        "dispatch_coordinator",
    ]


# --- HTTP ----------------------------------------------------------------------------------------


async def test_state_etag_returns_304_and_invalidates_on_write() -> None:
    async with client(Settings()) as c:
        first = await c.get("/api/state")
        etag = first.headers["etag"]
        assert (await c.get("/api/state", headers={"If-None-Match": etag})).status_code == 304
        await c.post("/api/requests", json={"location": {"lat": 19.95, "lng": 85.25}, "items": {"WATER": 5}})
        after = await c.get("/api/state", headers={"If-None-Match": etag})
        assert after.status_code == 200
        assert len(after.json()["orders"]) == 1


async def test_fleet_refresh_requires_operator_token() -> None:
    async with client(Settings(operator_token=TOKEN)) as c:  # type: ignore[arg-type]
        assert (await c.post("/api/fleet/refresh")).status_code == 401
        ok = await c.post("/api/fleet/refresh", headers={"X-Operator-Token": TOKEN})
        assert ok.status_code == 200
        assert set(ok.json()) >= {"moved", "rerouted", "held"}


async def test_idempotency_conflict_does_not_leak_request_id() -> None:
    async with client(Settings()) as c:
        h = {"Idempotency-Key": "client-key-0003"}
        body = {"location": {"lat": 19.95, "lng": 85.25}, "items": {"WATER": 5}}
        await c.post("/api/requests", json=body, headers=h)
        r = await c.post("/api/requests", json={**body, "items": {"FOOD": 5}}, headers=h)
        assert r.json() == {"error": "idempotency_conflict"}


def test_bad_order_id_is_rejected_by_path_validation() -> None:
    async def go() -> int:
        async with client(Settings()) as c:
            return (await c.post("/api/orders/bad id!/approve")).status_code

    assert asyncio.run(go()) == 422


# --- small units ----------------------------------------------------------------------------------


def test_client_ip_ignores_spoofed_forwarded_for() -> None:
    scope = {"client": ("203.0.113.9", 1234), "headers": [(b"x-forwarded-for", b"6.6.6.6")]}
    assert client_ip(scope) == "203.0.113.9"  # proxy resolution is uvicorn's job, not the app's


def test_cloud_trace_field_parsing() -> None:
    tid = "0123456789abcdef0123456789abcdef"
    scope = {"headers": [(b"x-cloud-trace-context", f"{tid}/42;o=1".encode())]}
    assert cloud_trace(scope, "proj") == f"projects/proj/traces/{tid}"
    assert cloud_trace(scope, None) is None
    assert cloud_trace({"headers": [(b"x-cloud-trace-context", b"../etc")]}, "proj") is None


@pytest.mark.parametrize("origin", ["*", "null", "http://localhost.evil.example", "https://a.example/path"])
def test_cors_origin_must_be_explicit(origin: str) -> None:
    with pytest.raises(ValueError, match="CORS"):
        Settings(cors_allowed_origins=(origin,))


def test_frontend_has_no_html_injection_sinks() -> None:
    """Server data reaches the DOM only as React text nodes; lock that invariant in."""
    sinks = re.compile(
        r"dangerouslySetInnerHTML|\.(innerHTML|outerHTML|insertAdjacentHTML)\b"
        r"|document\.write\(|\beval\(|new Function\("
    )
    sources = [p for p in (ROOT / "web" / "src").rglob("*") if p.suffix in {".ts", ".tsx"}]
    assert sources, "web/src not found"
    offenders = [str(p.relative_to(ROOT)) for p in sources if sinks.search(p.read_text())]
    assert offenders == []


def test_platform_entrypoint_imports() -> None:
    from fastapi import FastAPI  # noqa: PLC0415

    from app.main import app  # noqa: PLC0415

    assert isinstance(app, FastAPI)


async def test_dashboard_reads_only_newest_orders() -> None:
    engine, deps = build_simulation(Settings())
    ids = []
    for i in range(3):
        ids.append((await engine.submit(req(5 + i))).orders[0].id)
        deps.clock.advance(timedelta(minutes=1))  # type: ignore[attr-defined]
    newest = (await deps.repo.load_state(orders_limit=2)).orders
    assert [o.id for o in newest] == ids[:0:-1]  # newest first, oldest dropped
    assert len((await deps.repo.load_state()).orders) == 3


async def test_global_llm_budget_falls_back_to_template() -> None:
    from tests.fakes import FakeGemini  # noqa: PLC0415

    llm = FakeGemini(model="fake")
    engine, _ = build_simulation(Settings(llm_requests_per_minute=1), llm=llm)
    first, second = await engine.submit(req(5)), await engine.submit(req(6))
    assert (first.rationale_source, second.rationale_source) == ("llm", "template")
    assert second.orders  # dispatch is never throttled by the LLM budget
    assert len(llm.requests) == 1
