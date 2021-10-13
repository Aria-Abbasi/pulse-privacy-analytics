"""Composition root wiring storage, queue, collector, consumer and analytics."""

from __future__ import annotations

import asyncio
from typing import Any

from pulse.analytics.queries import Analytics
from pulse.config import Settings
from pulse.errors import StorageError
from pulse.ingestion.collector import Collector
from pulse.ingestion.queue import EventQueue, create_queue
from pulse.ingestion.worker import BatchConsumer
from pulse.logging import get_logger
from pulse.storage import Database

LOGGER = get_logger(__name__)


class PulseService:
    """Owns the long-lived resources of one Pulse process."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.database = Database(settings.database_url)
        self.queue: EventQueue | None = None
        self.collector: Collector | None = None
        self.consumer: BatchConsumer | None = None
        self.analytics: Analytics | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._started = False

    @property
    def started(self) -> bool:
        return self._started

    async def start(self) -> None:
        if self._started:
            return
        LOGGER.info("service_starting", extra={"fields": self.settings.describe()})
        await self.database.initialize()
        self.queue = await create_queue(self.settings)
        self.collector = Collector(
            database=self.database, queue=self.queue, settings=self.settings
        )
        self.consumer = BatchConsumer(
            queue=self.queue, database=self.database, settings=self.settings
        )
        self.analytics = Analytics(
            self.database, session_timeout_ms=self.settings.session_timeout_ms
        )
        if self.settings.worker_inline:
            self._worker_task = asyncio.create_task(self._worker_loop(), name="pulse-worker")
        self._started = True
        LOGGER.info(
            "service_started",
            extra={"fields": {"queue": self.queue.name, "worker_inline": self.settings.worker_inline}},
        )

    async def _worker_loop(self) -> None:
        if self.consumer is None:
            return
        try:
            await self.consumer.run_forever(self._stop)
        except asyncio.CancelledError:
            LOGGER.info("worker_stopped")
            raise
        except Exception as exc:  # pragma: no cover - defensive supervision
            LOGGER.exception("worker_crashed", extra={"fields": {"error": str(exc)}})

    async def stop(self) -> None:
        self._stop.set()
        if self._worker_task is not None:
            self._worker_task.cancel()
            await asyncio.gather(self._worker_task, return_exceptions=True)
            self._worker_task = None
        if self.queue is not None:
            await self.queue.close()
            self.queue = None
        await self.database.close()
        self._started = False
        LOGGER.info("service_stopped")

    async def drain(self, *, max_batches: int = 100) -> int:
        """Flush queued events synchronously (used by tests and the CLI)."""
        if self.consumer is None:
            raise StorageError("The service is not started")
        total = 0
        for _ in range(max_batches):
            handled = await self.consumer.run_once()
            reclaimed = await self.consumer.reclaim_once()
            total += handled + reclaimed
            if handled == 0 and reclaimed == 0:
                break
        return total

    async def health(self) -> dict[str, Any]:
        queue_snapshot: dict[str, Any] = {"backend": self.queue.name if self.queue else "none"}
        if self.queue is not None:
            try:
                queue_snapshot = await self.queue.snapshot()
            except Exception as exc:  # pragma: no cover - health must never raise
                queue_snapshot = {"backend": self.queue.name, "error": str(exc)}
        return {
            "database": await self.database.health(),
            "queue": queue_snapshot,
            "worker": self.consumer.health() if self.consumer else {},
        }
