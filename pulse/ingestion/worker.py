"""Batch consumer: XREADGROUP -> transaction -> XACK, with pending reclaim.

Delivery is at-least-once. Idempotency is provided by the events primary key and the
`ON CONFLICT DO NOTHING` insert, so a reclaimed message can safely be processed twice.
Messages are acknowledged only after the database transaction commits; a crash between
those points leaves the message pending, where `claim_stale` recovers it.

A batch that a constraint rejects permanently (for example an event whose site was deleted
while it sat in the stream) is retried row by row. Rows that can never be stored are
acknowledged and counted as dead letters instead of wedging the pending list forever.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from pulse.config import Settings
from pulse.errors import PermanentStorageError, QueueUnavailable, StorageError
from pulse.ingestion.queue import EventQueue, StreamMessage
from pulse.logging import get_logger
from pulse.storage import Database

LOGGER = get_logger(__name__)

REQUIRED_EVENT_FIELDS = (
    "id",
    "site_id",
    "kind",
    "path",
    "visitor_hash",
    "browser",
    "os",
    "occurred_at_ms",
    "received_at_ms",
)
VALID_KINDS = frozenset({"pageview", "event"})


@dataclass(slots=True)
class ConsumerStats:
    """Counters exposed through /api/health.

    processed counts rows that left the pending list (persisted or dead-lettered);
    inserted counts rows actually written; dead_lettered counts rows acked without a write.
    """

    batches: int = 0
    processed: int = 0
    inserted: int = 0
    duplicates: int = 0
    dropped: int = 0
    dead_lettered: int = 0
    failures: int = 0
    reclaimed: int = 0
    last_batch_at_ms: int | None = None
    last_error: str | None = None


@dataclass(slots=True)
class BatchConsumer:
    """Consume queued events into PostgreSQL/SQLite in transactional batches."""

    queue: EventQueue
    database: Database
    settings: Settings
    stats: ConsumerStats = field(default_factory=ConsumerStats)

    async def run_once(self) -> int:
        """Read and persist one batch. Returns the number of valid events handled."""
        messages = await self.queue.read_batch(
            consumer=self.settings.consumer_name,
            count=self.settings.batch_size,
            block_ms=self.settings.block_ms,
        )
        if not messages:
            return 0
        return await self._process(messages)

    async def reclaim_once(self) -> int:
        """Recover messages left pending by a crashed or stalled consumer."""
        messages = await self.queue.claim_stale(
            consumer=self.settings.consumer_name,
            min_idle_ms=self.settings.claim_idle_ms,
            count=self.settings.batch_size,
        )
        if not messages:
            return 0
        self.stats.reclaimed += len(messages)
        LOGGER.info(
            "pending_messages_reclaimed",
            extra={"fields": {"count": len(messages)}},
        )
        return await self._process(messages)

    async def _process(self, messages: list[StreamMessage]) -> int:
        valid: list[StreamMessage] = []
        invalid_ids: list[str] = []
        for message in messages:
            if message.corrupt or not self._is_valid(message.event):
                invalid_ids.append(message.id)
            else:
                valid.append(message)
        if invalid_ids:
            self.stats.dropped += len(invalid_ids)
            LOGGER.warning(
                "invalid_stream_messages_dropped",
                extra={"fields": {"count": len(invalid_ids)}},
            )
            await self.queue.ack(invalid_ids)
        if not valid:
            return 0
        try:
            inserted = await self.database.insert_events([message.event for message in valid])
        except PermanentStorageError as exc:
            LOGGER.warning(
                "batch_rejected_falling_back_to_row_flush",
                extra={"fields": {"count": len(valid), "error": str(exc)}},
            )
            return await self._flush_rows(valid)
        except StorageError as exc:
            self.stats.failures += 1
            self.stats.last_error = str(exc)
            LOGGER.error(
                "batch_flush_failed",
                extra={"fields": {"count": len(valid), "error": str(exc)}},
            )
            return 0
        await self.queue.ack([message.id for message in valid])
        self._record_flush(inserted, len(valid))
        LOGGER.info(
            "batch_flushed",
            extra={
                "fields": {
                    "received": len(valid),
                    "inserted": inserted,
                    "duplicates": len(valid) - inserted,
                }
            },
        )
        return len(valid)

    async def _flush_rows(self, messages: list[StreamMessage]) -> int:
        """Isolate a poisoned row so the rest of the batch still makes progress."""
        resolved: list[str] = []
        inserted_total = 0
        duplicates = 0
        dead = 0
        for message in messages:
            try:
                inserted = await self.database.insert_events([message.event])
            except PermanentStorageError as exc:
                resolved.append(message.id)
                dead += 1
                LOGGER.warning(
                    "event_dead_lettered",
                    extra={"fields": {"message_id": message.id, "reason": str(exc)}},
                )
            except StorageError as exc:
                self.stats.failures += 1
                self.stats.last_error = str(exc)
                LOGGER.error(
                    "single_event_flush_failed",
                    extra={"fields": {"error": str(exc)}},
                )
                break
            else:
                resolved.append(message.id)
                inserted_total += inserted
                duplicates += 1 - inserted
        if resolved:
            await self.queue.ack(resolved)
        self.stats.batches += 1
        self.stats.processed += len(resolved)
        self.stats.inserted += inserted_total
        self.stats.duplicates += duplicates
        self.stats.dead_lettered += dead
        self.stats.last_batch_at_ms = int(time.time() * 1000)
        if dead:
            LOGGER.warning(
                "batch_dead_lettered",
                extra={"fields": {"count": dead, "resolved": len(resolved)}},
            )
        return len(resolved)

    def _record_flush(self, inserted: int, received: int) -> None:
        self.stats.batches += 1
        self.stats.processed += received
        self.stats.inserted += inserted
        self.stats.duplicates += received - inserted
        self.stats.last_batch_at_ms = int(time.time() * 1000)

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Consume until `stop` is set, reclaiming stale messages periodically."""
        last_reclaim = 0.0
        while not stop.is_set():
            try:
                processed = await self.run_once()
                now = time.monotonic()
                if now - last_reclaim >= 5.0:
                    await self.reclaim_once()
                    last_reclaim = now
                if processed == 0:
                    await asyncio.sleep(0.05)
            except QueueUnavailable as exc:
                self.stats.failures += 1
                self.stats.last_error = str(exc)
                LOGGER.error(
                    "queue_unavailable", extra={"fields": {"error": str(exc)}}
                )
                await asyncio.sleep(1.0)
            except asyncio.CancelledError:
                raise

    def health(self) -> dict[str, Any]:
        return {"consumer": self.settings.consumer_name, **asdict(self.stats)}

    @staticmethod
    def _is_valid(event: dict[str, Any]) -> bool:
        if not isinstance(event, dict):
            return False
        for key in REQUIRED_EVENT_FIELDS:
            if key not in event:
                return False
        if event.get("kind") not in VALID_KINDS:
            return False
        for key in ("occurred_at_ms", "received_at_ms"):
            if not isinstance(event[key], int):
                return False
        for key in ("id", "site_id", "path", "visitor_hash", "browser", "os"):
            if not isinstance(event[key], str) or not event[key]:
                return False
        return True
