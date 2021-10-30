"""Queue contract tests run against both the memory and Redis implementations."""

from __future__ import annotations

from collections.abc import AsyncIterator

import fakeredis.aioredis
import pytest
import pytest_asyncio

from pulse.errors import QueueFull, QueueUnavailable
from pulse.ingestion.queue import EventQueue, MemoryStreamQueue, RedisStreamQueue, redact_url


@pytest_asyncio.fixture(params=["memory", "redis"])
async def queue(request: pytest.FixtureRequest) -> AsyncIterator[EventQueue]:
    if request.param == "memory":
        instance: EventQueue = MemoryStreamQueue(maxlen=50)
    else:
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        instance = RedisStreamQueue(
            "redis://fake:6379/0",
            stream_key="pulse:test",
            group="test-group",
            maxlen=50,
            client=client,
        )
    await instance.connect()
    try:
        yield instance
    finally:
        await instance.close()


async def test_add_read_and_ack(queue: EventQueue) -> None:
    first = await queue.add({"id": "1", "kind": "pageview"})
    await queue.add({"id": "2", "kind": "pageview"})
    await queue.add({"id": "3", "kind": "event"})
    assert await queue.depth() == 3

    batch = await queue.read_batch(consumer="c1", count=2, block_ms=0)
    assert [message.event["id"] for message in batch] == ["1", "2"]
    assert await queue.pending_count() == 2
    assert await queue.depth() == 1

    acknowledged = await queue.ack([batch[0].id])
    assert acknowledged == 1
    assert await queue.pending_count() == 1

    rest = await queue.read_batch(consumer="c1", count=10, block_ms=0)
    assert [message.event["id"] for message in rest] == ["3"]
    assert rest[0].id != first


async def test_duplicate_ack_is_safe(queue: EventQueue) -> None:
    await queue.add({"id": "1"})
    batch = await queue.read_batch(consumer="c1", count=1, block_ms=0)
    assert await queue.ack([batch[0].id]) == 1
    assert await queue.ack([batch[0].id]) == 0
    assert await queue.ack([]) == 0
    assert await queue.pending_count() == 0


async def test_claim_stale_reassigns_pending(queue: EventQueue) -> None:
    await queue.add({"id": "1"})
    batch = await queue.read_batch(consumer="crashed", count=1, block_ms=0)
    assert len(batch) == 1
    claimed = await queue.claim_stale(consumer="recovery", min_idle_ms=0, count=10)
    assert len(claimed) == 1
    assert claimed[0].id == batch[0].id
    assert claimed[0].deliveries >= 1
    assert await queue.ack([claimed[0].id]) == 1
    assert await queue.pending_count() == 0


async def test_claim_respects_the_idle_threshold(queue: EventQueue) -> None:
    await queue.add({"id": "1"})
    await queue.read_batch(consumer="c1", count=1, block_ms=0)
    assert await queue.claim_stale(consumer="c2", min_idle_ms=600000, count=10) == []


async def test_read_batch_honours_the_count(queue: EventQueue) -> None:
    for index in range(5):
        await queue.add({"id": str(index)})
    batch = await queue.read_batch(consumer="c1", count=3, block_ms=0)
    assert len(batch) == 3
    assert await queue.depth() == 2


async def test_snapshot_reports_backend_state(queue: EventQueue) -> None:
    await queue.add({"id": "1"})
    snapshot = await queue.snapshot()
    assert snapshot["backend"] in {"memory", "redis"}
    assert snapshot["depth"] == 1
    assert snapshot["pending"] == 0


def test_redis_urls_are_redacted_before_logging() -> None:
    assert redact_url("redis://:supersecret@cache:6379/0") == "redis://***@cache:6379/0"
    assert redact_url("redis://user:supersecret@cache:6379/0") == "redis://***@cache:6379/0"
    assert redact_url("redis://cache:6379/0") == "redis://cache:6379/0"
    assert redact_url("redis://:supersecret@[::1]:6379/0") == "redis://***@[::1]:6379/0"
    assert "supersecret" not in redact_url("redis://:supersecret@127.0.0.1:1/0")


async def test_connection_errors_never_leak_credentials() -> None:
    queue = RedisStreamQueue(
        "redis://:supersecret@127.0.0.1:1/0",
        stream_key="pulse:test",
        group="test-group",
        maxlen=10,
    )
    with pytest.raises(QueueUnavailable) as captured:
        await queue.connect()
    assert "supersecret" not in str(captured.value)
    assert "***@" in str(captured.value)


async def test_memory_queue_bounds_its_size() -> None:
    bounded = MemoryStreamQueue(maxlen=2)
    await bounded.connect()
    await bounded.add({"id": "1"})
    await bounded.add({"id": "2"})
    with pytest.raises(QueueFull):
        await bounded.add({"id": "3"})
    await bounded.close()
