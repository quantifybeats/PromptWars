"""Cache (TTL + single-flight), rate limiting, metrics, clocks and simulation mocks."""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timedelta

import pytest

from app.models import LatLng, SupplyItem
from app.services.cache import TTLCache
from app.services.clock import ManualClock, SystemClock
from app.services.metrics import Metrics, Outcome
from app.services.mocks import InMemoryRepository, SimRouteProvider, SimWeatherProvider
from app.services.protocols import Repository, RoutingUnavailableError, StockConflictError
from app.services.ratelimit import KeyedRateLimiter, TokenBucket
from app.services.seed import seed_depots, seed_vehicles
from app.tools.audit import build_event
from tests.conftest import T0


class FakeTime:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


# --- cache -----------------------------------------------------------------------------------------


async def test_cache_hit_miss_and_ttl_expiry() -> None:
    clock, metrics, calls = FakeTime(), Metrics(), []

    async def load() -> int:
        calls.append(1)
        return len(calls)

    cache: TTLCache[int] = TTLCache(ttl_seconds=600, service="svc", metrics=metrics, time_fn=clock)
    assert await cache.get_or_load("k", load) == 1
    assert await cache.get_or_load("k", load) == 1
    clock.t += 599
    assert await cache.get_or_load("k", load) == 1
    clock.t += 2
    assert await cache.get_or_load("k", load) == 2
    assert metrics.snapshot() == {"svc": {"hit": 2, "miss": 2}}


async def test_single_flight_dedupes_concurrent_loads() -> None:
    metrics, calls = Metrics(), []
    gate = asyncio.Event()

    async def slow() -> str:
        calls.append(1)
        await gate.wait()
        return "v"

    cache: TTLCache[str] = TTLCache(ttl_seconds=600, service="svc", metrics=metrics)
    tasks = [asyncio.create_task(cache.get_or_load("k", slow)) for _ in range(5)]
    await asyncio.sleep(0)
    gate.set()
    assert await asyncio.gather(*tasks) == ["v"] * 5
    assert len(calls) == 1
    assert metrics.get("svc", Outcome.MISS) == 1


async def test_failed_load_is_not_cached_and_propagates_to_waiters() -> None:
    cache: TTLCache[str] = TTLCache(ttl_seconds=600, service="svc", metrics=Metrics())
    gate = asyncio.Event()

    async def boom() -> str:
        await gate.wait()
        raise RuntimeError("upstream down")

    first = asyncio.create_task(cache.get_or_load("k", boom))
    await asyncio.sleep(0)
    second = asyncio.create_task(cache.get_or_load("k", boom))
    await asyncio.sleep(0)
    gate.set()
    for task in (first, second):
        with pytest.raises(RuntimeError, match="upstream down"):
            await task
    assert len(cache) == 0


async def test_cache_evicts_least_recently_used() -> None:
    cache: TTLCache[int] = TTLCache(ttl_seconds=600, service="s", metrics=Metrics(), max_entries=2)

    async def one() -> int:
        return 1

    for key in ("a", "b", "c"):
        await cache.get_or_load(key, one)
    assert len(cache) == 2


# --- rate limiting -----------------------------------------------------------------------------------


def test_token_bucket_burst_then_refill() -> None:
    clock = FakeTime()
    bucket = TokenBucket(rate_per_sec=1.0, capacity=2, time_fn=clock)
    assert bucket.try_acquire()
    assert bucket.try_acquire()
    assert not bucket.try_acquire()
    assert bucket.wait_time() == pytest.approx(1.0)
    clock.t += 1.0
    assert bucket.try_acquire()


async def test_token_bucket_acquire_respects_max_wait() -> None:
    clock = FakeTime()
    bucket = TokenBucket(rate_per_sec=0.1, capacity=1, time_fn=clock)
    assert await bucket.acquire(max_wait=0)
    assert not await bucket.acquire(max_wait=1.0)  # next token is 10 s away


def test_token_bucket_rejects_bad_params() -> None:
    with pytest.raises(ValueError, match="positive"):
        TokenBucket(rate_per_sec=0, capacity=1)


def test_keyed_limiter_isolates_clients_and_bounds_memory() -> None:
    limiter = KeyedRateLimiter(per_minute=60, burst=1, max_keys=2)
    assert limiter.allow("a")
    assert not limiter.allow("a")
    assert limiter.allow("b")
    assert limiter.allow("c")  # evicts oldest key, never grows unbounded
    assert len(limiter._buckets) == 2


# --- clocks ---------------------------------------------------------------------------------------------


def test_manual_clock_requires_tz_and_advances() -> None:
    with pytest.raises(ValueError, match="timezone"):
        ManualClock(datetime(2026, 1, 1))
    clock = ManualClock(T0)
    clock.advance(timedelta(minutes=10))
    assert clock.now() == T0 + timedelta(minutes=10)
    assert SystemClock().now().tzinfo is not None


# --- simulation mocks -----------------------------------------------------------------------------------


async def test_sim_weather_storm_moves_and_is_reproducible() -> None:
    clock = ManualClock(T0)
    a = SimWeatherProvider(clock_now=clock.now, start=T0, rng=random.Random(1))
    b = SimWeatherProvider(clock_now=clock.now, start=T0, rng=random.Random(1))
    eye0 = a.eye(T0)
    pts = [eye0, LatLng(lat=21.0, lng=84.6)]
    s1, s2 = await a.sample(pts), await b.sample(pts)
    assert s1 == s2
    assert s1[0].wind_gusts_kmh > 120
    assert s1[1].wind_gusts_kmh < 10
    assert a.eye(T0 + timedelta(hours=9)) != eye0
    assert a.eye(T0 + timedelta(days=5)) == a.eye(T0 + timedelta(hours=18))


async def test_sim_router_alternatives_and_outage() -> None:
    router = SimRouteProvider(speed_kmh=40, road_factor=1.3)
    a, b = LatLng(lat=20.0, lng=85.0), LatLng(lat=20.0, lng=85.5)
    routes = await router.directions(a, b, avoid=None, alternatives=3)
    assert len(routes) == 3
    assert routes[0].duration_min < routes[1].duration_min
    router.fail_with = "503"
    with pytest.raises(RoutingUnavailableError):
        await router.directions(a, b, avoid=None, alternatives=1)


async def test_repository_reserve_is_atomic_and_idempotent() -> None:
    repo = InMemoryRepository(seed_depots(), seed_vehicles())
    assert isinstance(repo, Repository)
    items = {SupplyItem.WATER: 100}
    assert await repo.reserve_stock("o1", "D-BBSR", items)
    assert not await repo.reserve_stock("o1", "D-BBSR", items)  # replay: no double decrement
    depots, *_ = await repo.load_state()
    assert next(d for d in depots if d.id == "D-BBSR").stock[SupplyItem.WATER] == 1100
    with pytest.raises(StockConflictError):
        await repo.reserve_stock("o2", "D-BBSR", {SupplyItem.WATER: 10_000})
    await repo.release_stock("o1")
    await repo.release_stock("o1")  # second release is a no-op
    depots, *_ = await repo.load_state()
    assert next(d for d in depots if d.id == "D-BBSR").stock[SupplyItem.WATER] == 1200


async def test_repository_audit_rejects_broken_chain() -> None:
    repo = InMemoryRepository([], [])
    ev0 = build_event(
        None, timestamp=T0, actor="a", action="x", entity_id="e", inputs={}, outcome="o", reason=""
    )
    await repo.append_audit(ev0)
    with pytest.raises(StockConflictError):
        await repo.append_audit(ev0)  # same seq again
    assert await repo.last_audit() == ev0
    assert await repo.list_audit(10) == [ev0]


async def test_repository_idempotency_keys_are_write_once() -> None:
    repo = InMemoryRepository([], [])
    await repo.put_idempotent("k", "r1")
    await repo.put_idempotent("k", "r2")
    assert await repo.get_idempotent("k") == "r1"
