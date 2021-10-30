"""Collector internals: site cache, rate limiting, clocks and normalization."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from pulse.errors import SiteNotFound
from pulse.ingestion.collector import Collector, SiteCache, TokenBucket, _referrer_host
from pulse.schemas import CollectPayload
from pulse.service import PulseService


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.value = start

    def __call__(self) -> float:
        return self.value


class CountingDatabase:
    def __init__(self, site: dict) -> None:
        self.site = site
        self.calls = 0

    async def get_site_by_key(self, public_key: str):
        self.calls += 1
        return self.site if public_key == self.site["public_key"] else None


async def test_site_cache_avoids_repeated_lookups() -> None:
    site = {"id": "site_a", "public_key": "pk_" + "a" * 24}
    database = CountingDatabase(site)
    clock = FakeClock()
    cache = SiteCache(database, ttl_seconds=30, clock=clock)
    assert await cache.get(site["public_key"]) == site
    assert await cache.get(site["public_key"]) == site
    assert database.calls == 1
    clock.value += 31
    assert await cache.get(site["public_key"]) == site
    assert database.calls == 2
    cache.invalidate(site["public_key"])
    await cache.get(site["public_key"])
    assert database.calls == 3
    assert await cache.get("pk_" + "b" * 24) is None


async def test_token_bucket_limits_and_refills() -> None:
    clock = FakeClock()
    bucket = TokenBucket(2, clock=clock)
    assert bucket.allow("site") is True
    assert bucket.allow("site") is True
    assert bucket.allow("site") is False
    clock.value += 30
    assert bucket.allow("site") is True
    unlimited = TokenBucket(0, clock=clock)
    for _ in range(100):
        assert unlimited.allow("site") is True


def test_referrer_host_is_reduced_to_the_hostname() -> None:
    assert _referrer_host("https://News.Example.com/story?utm_source=x") == "news.example.com"
    assert _referrer_host("https://example.com:8443/a") == "example.com"
    assert _referrer_host(None) is None
    assert _referrer_host("") is None


async def test_clock_skew_is_clamped() -> None:
    collector = Collector.__new__(Collector)
    collector.settings = SimpleNamespace(max_clock_skew_ms=60_000)
    now = 1_700_000_000_000
    assert collector._occurred_at(None, now) == now
    assert collector._occurred_at(now - 30_000, now) == now - 30_000
    assert collector._occurred_at(now - 3_600_000, now) == now
    assert collector._occurred_at(now + 3_600_000, now) == now


async def test_event_ids_are_namespaced_per_site() -> None:
    assert Collector._event_id("site_a", "abcdefgh") == "site_a:abcdefgh"
    generated = Collector._event_id("site_a", None)
    assert generated.startswith("site_a:")
    assert len(generated) > len("site_a:")


async def test_collector_rejects_unknown_sites(service: PulseService) -> None:
    collector = service.collector
    assert collector is not None
    payload = CollectPayload.model_validate(
        {"site": "pk_" + "f" * 24, "kind": "pageview", "path": "/"}
    )
    context = SimpleNamespace(
        client_ip="127.0.0.1", user_agent="Mozilla/5.0 Chrome/120", now_ms=1, origin=None
    )
    with pytest.raises(SiteNotFound):
        await collector.ingest(payload, context)
