"""Redis Streams queue with an in-memory fallback of identical semantics.

Both implementations expose the same contract: append, consumer-group read (which moves
messages into the consumer's pending list), explicit ack, and stale-claim of pending
messages. That parity lets the test suite exercise the exact code paths used in
production against a deterministic in-process queue.
"""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pulse.config import Settings
from pulse.errors import QueueFull, QueueUnavailable
from pulse.logging import get_logger

try:
    import orjson

    def _decode(raw: str) -> Any:
        return orjson.loads(raw)

    def _encode(value: Any) -> str:
        return orjson.dumps(value).decode("utf-8")

except ImportError:  # pragma: no cover - orjson is a declared dependency
    import json

    def _decode(raw: str) -> Any:
        return json.loads(raw)

    def _encode(value: Any) -> str:
        return json.dumps(value, separators=(",", ":"))


LOGGER = get_logger(__name__)


def redact_url(url: str) -> str:
    """Strip credentials from a DSN before it reaches a log line or exception."""
    try:
        parts = urlsplit(url)
        if parts.username is None and parts.password is None:
            return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        try:
            port = parts.port
        except ValueError:
            port = None
        if port is not None:
            host = f"{host}:{port}"
        return urlunsplit((parts.scheme, f"***@{host}", parts.path, "", ""))
    except ValueError:
        return "[redacted-url]"


@dataclass(slots=True)
class StreamMessage:
    """One queued event plus its stream bookkeeping."""

    id: str
    event: dict[str, Any]
    deliveries: int = 1
    corrupt: bool = False


class EventQueue(ABC):
    """Minimal consumer-group queue interface."""

    name: str = "abstract"

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def add(self, event: dict[str, Any]) -> str: ...

    @abstractmethod
    async def read_batch(
        self, *, consumer: str, count: int, block_ms: int
    ) -> list[StreamMessage]: ...

    @abstractmethod
    async def ack(self, ids: list[str]) -> int: ...

    @abstractmethod
    async def claim_stale(
        self, *, consumer: str, min_idle_ms: int, count: int
    ) -> list[StreamMessage]: ...

    @abstractmethod
    async def pending_count(self) -> int: ...

    @abstractmethod
    async def depth(self) -> int: ...

    async def snapshot(self) -> dict[str, Any]:
        return {
            "backend": self.name,
            "depth": await self.depth(),
            "pending": await self.pending_count(),
        }


@dataclass(slots=True)
class _Pending:
    event: dict[str, Any]
    consumer: str
    delivered_at: float
    deliveries: int


class MemoryStreamQueue(EventQueue):
    """Bounded in-process queue with Redis-compatible pending semantics."""

    name = "memory"

    def __init__(self, *, maxlen: int = 100_000, clock=time.monotonic) -> None:
        self.maxlen = maxlen
        self._clock = clock
        self._items: deque[tuple[str, dict[str, Any]]] = deque()
        self._pending: dict[str, _Pending] = {}
        self._sequence = 0
        self._lock = asyncio.Lock()
        self._signal = asyncio.Event()

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        async with self._lock:
            self._items.clear()
            self._pending.clear()

    async def add(self, event: dict[str, Any]) -> str:
        async with self._lock:
            if self.maxlen > 0 and len(self._items) >= self.maxlen:
                raise QueueFull(
                    "The ingestion queue is full; retry after the consumer catches up"
                )
            self._sequence += 1
            message_id = f"{self._sequence}-0"
            self._items.append((message_id, event))
            self._signal.set()
            return message_id

    async def read_batch(
        self, *, consumer: str, count: int, block_ms: int
    ) -> list[StreamMessage]:
        deadline = self._clock() + max(block_ms, 0) / 1000.0
        while True:
            async with self._lock:
                batch: list[StreamMessage] = []
                while self._items and len(batch) < count:
                    message_id, event = self._items.popleft()
                    self._pending[message_id] = _Pending(
                        event=event,
                        consumer=consumer,
                        delivered_at=self._clock(),
                        deliveries=1,
                    )
                    batch.append(StreamMessage(id=message_id, event=event))
                if batch:
                    return batch
                self._signal.clear()
            remaining = deadline - self._clock()
            if block_ms <= 0 or remaining <= 0:
                return []
            try:
                await asyncio.wait_for(self._signal.wait(), timeout=remaining)
            except TimeoutError:
                return []

    async def ack(self, ids: list[str]) -> int:
        if not ids:
            return 0
        async with self._lock:
            acknowledged = 0
            for message_id in ids:
                if self._pending.pop(message_id, None) is not None:
                    acknowledged += 1
            return acknowledged

    async def claim_stale(
        self, *, consumer: str, min_idle_ms: int, count: int
    ) -> list[StreamMessage]:
        now = self._clock()
        async with self._lock:
            claimed: list[StreamMessage] = []
            for message_id, pending in list(self._pending.items()):
                if len(claimed) >= count:
                    break
                if (now - pending.delivered_at) * 1000.0 < min_idle_ms:
                    continue
                pending.consumer = consumer
                pending.delivered_at = now
                pending.deliveries += 1
                claimed.append(
                    StreamMessage(
                        id=message_id, event=pending.event, deliveries=pending.deliveries
                    )
                )
            return claimed

    async def pending_count(self) -> int:
        async with self._lock:
            return len(self._pending)

    async def depth(self) -> int:
        async with self._lock:
            return len(self._items)


class RedisStreamQueue(EventQueue):
    """Redis Streams producer/consumer using XADD, XREADGROUP, XACK and XAUTOCLAIM."""

    name = "redis"

    def __init__(
        self,
        url: str,
        *,
        stream_key: str,
        group: str,
        maxlen: int,
        client: Any | None = None,
    ) -> None:
        self._url = url
        self.stream_key = stream_key
        self.group = group
        self.maxlen = maxlen
        self._client = client

    async def connect(self) -> None:
        if self._client is None:
            try:
                from redis.asyncio import Redis
                from redis.exceptions import RedisError
            except ImportError as exc:  # pragma: no cover - redis is a declared dependency
                raise QueueUnavailable("The redis client library is not installed") from exc
            try:
                self._client = Redis.from_url(
                    self._url,
                    encoding="utf-8",
                    decode_responses=True,
                    socket_timeout=10,
                    socket_connect_timeout=5,
                    health_check_interval=30,
                )
                await self._client.ping()
            except (RedisError, OSError) as exc:
                raise QueueUnavailable(
                    f"Redis is not reachable at {redact_url(self._url)}"
                ) from exc
        try:
            await self._client.xgroup_create(
                self.stream_key, self.group, id="0", mkstream=True
            )
        except Exception as exc:  # redis raises ResponseError for BUSYGROUP
            if "BUSYGROUP" not in str(exc):
                raise QueueUnavailable("Unable to create the consumer group") from exc

    async def close(self) -> None:
        client = self._client
        self._client = None
        if client is None:
            return
        closer = getattr(client, "aclose", None) or getattr(client, "close", None)
        if closer is not None:
            await closer()

    def _require(self) -> Any:
        if self._client is None:
            raise QueueUnavailable("The Redis queue is not connected")
        return self._client

    async def add(self, event: dict[str, Any]) -> str:
        client = self._require()
        kwargs: dict[str, Any] = {}
        if self.maxlen > 0:
            kwargs["maxlen"] = self.maxlen
            kwargs["approximate"] = True
        try:
            return str(await client.xadd(self.stream_key, {"payload": _encode(event)}, **kwargs))
        except Exception as exc:
            raise QueueUnavailable("Unable to append to the event stream") from exc

    async def read_batch(
        self, *, consumer: str, count: int, block_ms: int
    ) -> list[StreamMessage]:
        client = self._require()
        try:
            response = await client.xreadgroup(
                self.group,
                consumer,
                {self.stream_key: ">"},
                count=count,
                block=block_ms if block_ms > 0 else None,
            )
        except Exception as exc:
            raise QueueUnavailable("Unable to read from the event stream") from exc
        messages: list[StreamMessage] = []
        for _stream, entries in response or []:
            for message_id, fields in entries:
                payload = fields.get("payload") if isinstance(fields, dict) else None
                if not payload:
                    messages.append(StreamMessage(id=str(message_id), event={}, corrupt=True))
                    continue
                try:
                    event = _decode(payload)
                except (ValueError, TypeError):
                    messages.append(StreamMessage(id=str(message_id), event={}, corrupt=True))
                    continue
                if not isinstance(event, dict):
                    messages.append(StreamMessage(id=str(message_id), event={}, corrupt=True))
                    continue
                messages.append(StreamMessage(id=str(message_id), event=event))
        return messages

    async def ack(self, ids: list[str]) -> int:
        if not ids:
            return 0
        client = self._require()
        try:
            return int(await client.xack(self.stream_key, self.group, *ids))
        except Exception as exc:
            raise QueueUnavailable("Unable to acknowledge stream messages") from exc

    async def claim_stale(
        self, *, consumer: str, min_idle_ms: int, count: int
    ) -> list[StreamMessage]:
        client = self._require()
        try:
            result = await client.xautoclaim(
                self.stream_key,
                self.group,
                consumer,
                min_idle_time=min_idle_ms,
                start_id="0-0",
                count=count,
            )
        except Exception:
            return await self._claim_with_pending(consumer, min_idle_ms, count)
        entries = result[1] if len(result) >= 2 else []
        messages: list[StreamMessage] = []
        for entry in entries:
            message_id, fields = entry[0], entry[1]
            payload = fields.get("payload") if isinstance(fields, dict) else None
            try:
                event = _decode(payload) if payload else {}
            except (ValueError, TypeError):
                event = {}
            messages.append(
                StreamMessage(
                    id=str(message_id),
                    event=event if isinstance(event, dict) else {},
                    corrupt=not event,
                )
            )
        return messages

    async def _claim_with_pending(
        self, consumer: str, min_idle_ms: int, count: int
    ) -> list[StreamMessage]:
        client = self._require()
        try:
            pending = await client.xpending_range(
                self.stream_key, self.group, min="-", max="+", count=count
            )
        except Exception as exc:
            raise QueueUnavailable("Unable to inspect pending messages") from exc
        stale = [row for row in pending if int(row.get("time_relative", 0)) >= min_idle_ms]
        if not stale:
            return []
        ids = [row["message_id"] for row in stale]
        try:
            entries = await client.xclaim(
                self.stream_key,
                self.group,
                consumer,
                min_idle_time=min_idle_ms,
                message_ids=ids,
            )
        except Exception as exc:
            raise QueueUnavailable("Unable to claim pending messages") from exc
        messages: list[StreamMessage] = []
        for message_id, fields in entries or []:
            payload = fields.get("payload") if isinstance(fields, dict) else None
            try:
                event = _decode(payload) if payload else {}
            except (ValueError, TypeError):
                event = {}
            messages.append(
                StreamMessage(
                    id=str(message_id),
                    event=event if isinstance(event, dict) else {},
                    corrupt=not event,
                )
            )
        return messages

    async def pending_count(self) -> int:
        client = self._require()
        try:
            summary = await client.xpending(self.stream_key, self.group)
        except Exception as exc:
            raise QueueUnavailable("Unable to read the pending list") from exc
        if isinstance(summary, dict):
            return int(summary.get("pending", 0))
        if isinstance(summary, (list, tuple)) and summary:
            return int(summary[0])
        return 0

    async def depth(self) -> int:
        """Number of entries added to the stream but not yet delivered to the group."""
        client = self._require()
        try:
            groups = await client.xinfo_groups(self.stream_key)
            for group in groups:
                if str(group.get("name")) == self.group and group.get("lag") is not None:
                    return int(group["lag"])
        except Exception:
            LOGGER.debug("xinfo_groups_unavailable_falling_back")
        try:
            length = int(await client.xlen(self.stream_key))
            return max(0, length - await self.pending_count())
        except Exception as exc:
            raise QueueUnavailable("Unable to read the stream length") from exc


async def create_queue(settings: Settings, *, client: Any | None = None) -> EventQueue:
    """Build the configured queue, falling back to memory in auto mode."""
    if settings.queue_backend == "memory":
        queue = MemoryStreamQueue(maxlen=settings.stream_max_len)
        await queue.connect()
        return queue
    redis_queue = RedisStreamQueue(
        settings.redis_url,
        stream_key=settings.stream_key,
        group=settings.consumer_group,
        maxlen=settings.stream_max_len,
        client=client,
    )
    if settings.queue_backend == "redis" or (client is not None):
        await redis_queue.connect()
        return redis_queue
    if not settings.redis_url:
        memory = MemoryStreamQueue(maxlen=settings.stream_max_len)
        await memory.connect()
        return memory
    try:
        await redis_queue.connect()
        return redis_queue
    except QueueUnavailable as exc:
        if settings.is_production:
            raise
        LOGGER.warning(
            "redis_unavailable_using_memory_queue",
            extra={"fields": {"error": str(exc)}},
        )
        memory = MemoryStreamQueue(maxlen=settings.stream_max_len)
        await memory.connect()
        return memory
