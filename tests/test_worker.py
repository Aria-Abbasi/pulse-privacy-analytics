"""Batch consumer: transactional flush, idempotency, reclaim and parity."""

from __future__ import annotations

from collections.abc import AsyncIterator

import fakeredis.aioredis
import pytest
import pytest_asyncio

from pulse.errors import StorageError
from pulse.ingestion.queue import EventQueue, MemoryStreamQueue, RedisStreamQueue
from pulse.ingestion.worker import BatchConsumer
from pulse.service import PulseService
from tests.helpers import epoch_ms, make_event, moment


@pytest_asyncio.fixture(params=["memory", "redis"])
async def consumer_pair(
    request: pytest.FixtureRequest, service: PulseService
) -> AsyncIterator[tuple[EventQueue, BatchConsumer]]:
    if request.param == "memory":
        queue: EventQueue = MemoryStreamQueue(maxlen=100)
    else:
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        queue = RedisStreamQueue(
            "redis://fake:6379/0",
            stream_key="pulse:test",
            group="workers",
            maxlen=100,
            client=client,
        )
    await queue.connect()
    consumer = BatchConsumer(queue=queue, database=service.database, settings=service.settings)
    try:
        yield queue, consumer
    finally:
        await queue.close()


async def test_flush_persists_and_acknowledges(
    consumer_pair: tuple[EventQueue, BatchConsumer], service: PulseService
) -> None:
    queue, consumer = consumer_pair
    site = await service.database.create_site(name="Docs", domain="docs.example.com")
    row = make_event(site["id"], visitor="a" * 32, occurred_at_ms=epoch_ms(moment(2021, 10, 7, 9)))
    await queue.add(row)
    assert await consumer.run_once() == 1
    assert await service.database.count_events(site["id"]) == 1
    assert await queue.pending_count() == 0
    assert consumer.stats.inserted == 1
    rollups = await service.database.rollup_totals(site["id"])
    assert rollups == [{"day": "2021-10-07", "pageviews": 1, "events": 0}]


async def test_redelivery_is_idempotent(
    consumer_pair: tuple[EventQueue, BatchConsumer], service: PulseService
) -> None:
    queue, consumer = consumer_pair
    site = await service.database.create_site(name="Docs", domain="docs.example.com")
    row = make_event(site["id"], visitor="b" * 32, occurred_at_ms=epoch_ms(moment(2021, 10, 7, 9)))
    await queue.add(row)
    await queue.add(row)
    assert await consumer.run_once() == 2
    assert await service.database.count_events(site["id"]) == 1
    assert consumer.stats.duplicates == 1
    assert await queue.pending_count() == 0


async def test_failure_leaves_messages_pending_for_reclaim(
    consumer_pair: tuple[EventQueue, BatchConsumer],
    service: PulseService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue, consumer = consumer_pair
    site = await service.database.create_site(name="Docs", domain="docs.example.com")
    row = make_event(site["id"], visitor="c" * 32, occurred_at_ms=epoch_ms(moment(2021, 10, 7, 9)))
    original = service.database.insert_events
    calls = {"count": 0}

    async def flaky(rows):
        calls["count"] += 1
        if calls["count"] == 1:
            raise StorageError("database is down")
        return await original(rows)

    monkeypatch.setattr(service.database, "insert_events", flaky)
    await queue.add(row)
    assert await consumer.run_once() == 0
    assert consumer.stats.failures == 1
    assert await queue.pending_count() == 1
    assert await service.database.count_events(site["id"]) == 0

    assert await consumer.reclaim_once() == 1
    assert await service.database.count_events(site["id"]) == 1
    assert await queue.pending_count() == 0
    assert consumer.stats.reclaimed == 1


async def test_poisoned_row_is_dead_lettered(
    consumer_pair: tuple[EventQueue, BatchConsumer], service: PulseService
) -> None:
    queue, consumer = consumer_pair
    healthy_site = await service.database.create_site(name="Healthy", domain="healthy.example.com")
    doomed_site = await service.database.create_site(name="Doomed", domain="doomed.example.com")
    timestamp = epoch_ms(moment(2021, 10, 7, 9))
    healthy = make_event(
        healthy_site["id"], visitor="d" * 32, occurred_at_ms=timestamp
    )
    poison = make_event(doomed_site["id"], visitor="e" * 32, occurred_at_ms=timestamp)
    await queue.add(healthy)
    await queue.add(poison)
    await service.database.delete_site(doomed_site["id"])

    assert await consumer.run_once() == 2
    assert await service.database.count_events(healthy_site["id"]) == 1
    assert await service.database.count_events(doomed_site["id"]) == 0
    assert consumer.stats.inserted == 1
    assert consumer.stats.dead_lettered == 1
    assert consumer.stats.failures == 0
    assert await queue.pending_count() == 0

    await queue.add(make_event(healthy_site["id"], visitor="f" * 32, occurred_at_ms=timestamp + 1))
    assert await consumer.run_once() == 1
    assert await service.database.count_events(healthy_site["id"]) == 2


async def test_transient_outage_never_drops_healthy_rows(
    service: PulseService, monkeypatch: pytest.MonkeyPatch
) -> None:
    queue = MemoryStreamQueue(maxlen=10)
    await queue.connect()
    consumer = BatchConsumer(queue=queue, database=service.database, settings=service.settings)
    healthy_site = await service.database.create_site(
        name="Healthy", domain="transient.example.com"
    )
    doomed_site = await service.database.create_site(
        name="Doomed", domain="transient-doomed.example.com"
    )
    timestamp = epoch_ms(moment(2021, 10, 7, 9))
    healthy = make_event(healthy_site["id"], visitor="h" * 32, occurred_at_ms=timestamp)
    poison = make_event(doomed_site["id"], visitor="i" * 32, occurred_at_ms=timestamp)
    await queue.add(healthy)
    await queue.add(poison)
    await service.database.delete_site(doomed_site["id"])

    original = service.database.insert_events
    calls = {"count": 0}

    async def flaky(rows):
        calls["count"] += 1
        if calls["count"] <= 4:
            raise StorageError("database is down")
        return await original(rows)

    monkeypatch.setattr(service.database, "insert_events", flaky)
    for _ in range(3):
        await consumer.run_once()
        await consumer.reclaim_once()
    assert await queue.pending_count() == 2
    assert consumer.stats.dead_lettered == 0

    assert await consumer.reclaim_once() == 2
    assert await service.database.count_events(healthy_site["id"]) == 1
    assert consumer.stats.inserted == 1
    assert consumer.stats.dead_lettered == 1
    assert consumer.stats.failures >= 3
    assert await queue.pending_count() == 0
    await queue.close()


async def test_corrupt_messages_are_acked_and_dropped(
    consumer_pair: tuple[EventQueue, BatchConsumer], service: PulseService
) -> None:
    queue, consumer = consumer_pair
    await queue.add({"not": "an event"})
    assert await consumer.run_once() == 0
    assert consumer.stats.dropped == 1
    assert await queue.pending_count() == 0


async def test_consumer_health_reports_counters(
    consumer_pair: tuple[EventQueue, BatchConsumer]
) -> None:
    _queue, consumer = consumer_pair
    health = consumer.health()
    assert health["consumer"] == "test-consumer"
    assert health["processed"] == 0
    assert health["failures"] == 0
