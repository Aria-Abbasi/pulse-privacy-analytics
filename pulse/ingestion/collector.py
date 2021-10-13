"""Validation, bot filtering, hashing and enqueueing for `POST /collect`."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from pulse.config import Settings
from pulse.errors import OriginNotAllowed, RateLimited, SiteNotFound, ValidationError
from pulse.hashing import coarsen_viewport, visitor_hash
from pulse.ingestion.queue import EventQueue
from pulse.logging import get_logger, site_id_var
from pulse.schemas import CollectPayload
from pulse.storage import Database, encode_props
from pulse.ua import classify

LOGGER = get_logger(__name__)
SITE_CACHE_LIMIT = 1024


@dataclass(slots=True)
class CollectContext:
    client_ip: str
    user_agent: str
    now_ms: int
    origin: str | None = None


@dataclass(slots=True)
class CollectOutcome:
    accepted: bool
    event_id: str | None
    reason: str | None = None
    site_id: str | None = None


class SiteCache:
    """Small TTL cache so /collect does not hit the database on every beacon."""

    def __init__(self, database: Database, ttl_seconds: float, clock=time.monotonic) -> None:
        self._database = database
        self._ttl = ttl_seconds
        self._clock = clock
        self._entries: dict[str, tuple[dict[str, Any], float]] = {}

    async def get(self, public_key: str) -> dict[str, Any] | None:
        if self._ttl <= 0:
            return await self._database.get_site_by_key(public_key)
        now = self._clock()
        cached = self._entries.get(public_key)
        if cached is not None and cached[1] > now:
            return cached[0]
        site = await self._database.get_site_by_key(public_key)
        if site is None:
            self._entries.pop(public_key, None)
            return None
        if len(self._entries) >= SITE_CACHE_LIMIT:
            oldest = min(self._entries, key=lambda key: self._entries[key][1])
            self._entries.pop(oldest, None)
        self._entries[public_key] = (site, now + self._ttl)
        return site

    def invalidate(self, public_key: str | None = None) -> None:
        if public_key is None:
            self._entries.clear()
        else:
            self._entries.pop(public_key, None)


class TokenBucket:
    """Per-site token bucket used to bound beacon flooding."""

    def __init__(self, capacity: int, *, clock=time.monotonic) -> None:
        self.capacity = capacity
        self.refill_per_second = capacity / 60.0 if capacity > 0 else 0.0
        self._clock = clock
        self._state: dict[str, tuple[float, float]] = {}

    def allow(self, key: str) -> bool:
        if self.capacity <= 0:
            return True
        now = self._clock()
        tokens, last = self._state.get(key, (float(self.capacity), now))
        tokens = min(float(self.capacity), tokens + (now - last) * self.refill_per_second)
        if tokens < 1.0:
            self._state[key] = (tokens, now)
            return False
        self._state[key] = (tokens - 1.0, now)
        if len(self._state) > 10000:
            stale = [name for name, (_, seen) in self._state.items() if now - seen > 120]
            for name in stale:
                self._state.pop(name, None)
        return True


class Collector:
    """Turn a validated payload into a persisted-ready row and enqueue it."""

    def __init__(
        self,
        *,
        database: Database,
        queue: EventQueue,
        settings: Settings,
        clock=time.time,
    ) -> None:
        self.database = database
        self.queue = queue
        self.settings = settings
        self._clock = clock
        self.sites = SiteCache(database, settings.site_cache_ttl_seconds, clock=time.monotonic)
        self.rate_limiter = TokenBucket(settings.rate_limit_per_minute)

    async def ingest(self, payload: CollectPayload, context: CollectContext) -> CollectOutcome:
        site = await self.sites.get(payload.site)
        if site is None:
            raise SiteNotFound()
        site_id_var.set(site["id"])
        allowed = site.get("allowed_origins") or []
        if allowed and context.origin and context.origin not in allowed:
            raise OriginNotAllowed(
                "The request origin is not allowed for this site",
                details={"origin": context.origin or ""},
            )
        if self.settings.filter_bots and classify(context.user_agent).is_bot:
            LOGGER.info(
                "event_dropped_bot",
                extra={"fields": {"site_id": site["id"], "kind": payload.kind}},
            )
            return CollectOutcome(accepted=False, event_id=None, reason="bot", site_id=site["id"])
        if not self.rate_limiter.allow(site["id"]):
            raise RateLimited()
        occurred_at_ms = self._occurred_at(payload.ts, context.now_ms)
        moment = datetime.fromtimestamp(occurred_at_ms / 1000, tz=UTC)
        ua = classify(context.user_agent)
        digest = visitor_hash(
            secret=self.settings.hash_secret,
            site_id=site["id"],
            occurred_at=moment,
            client_ip=context.client_ip,
            user_agent=context.user_agent,
            language=payload.lang,
            viewport=payload.viewport,
        )
        event_id = self._event_id(site["id"], payload.event_id)
        row = {
            "id": event_id,
            "site_id": site["id"],
            "kind": payload.kind,
            "path": payload.path,
            "name": payload.name,
            "referrer_host": _referrer_host(payload.referrer),
            "utm_source": payload.utm.source,
            "utm_medium": payload.utm.medium,
            "utm_campaign": payload.utm.campaign,
            "visitor_hash": digest,
            "browser": ua.browser,
            "os": ua.os,
            "viewport_bucket": coarsen_viewport(payload.viewport),
            "language": (payload.lang or "").lower()[:16] or None,
            "occurred_at_ms": occurred_at_ms,
            "received_at_ms": context.now_ms,
            "props_json": encode_props(payload.props),
        }
        await self.queue.add(row)
        LOGGER.info(
            "event_accepted",
            extra={
                "fields": {
                    "site_id": site["id"],
                    "event_id": event_id,
                    "kind": payload.kind,
                    "queued": True,
                }
            },
        )
        return CollectOutcome(accepted=True, event_id=event_id, site_id=site["id"])

    def _occurred_at(self, client_ts: int | None, now_ms: int) -> int:
        if client_ts is None:
            return now_ms
        skew = self.settings.max_clock_skew_ms
        if abs(now_ms - client_ts) > skew:
            return now_ms
        return client_ts

    @staticmethod
    def _event_id(site_id: str, client_event_id: str | None) -> str:
        suffix = client_event_id or uuid.uuid4().hex
        if len(suffix) < 8:
            raise ValidationError("event_id must contain at least 8 characters")
        return f"{site_id}:{suffix}"


def _referrer_host(referrer: str | None) -> str | None:
    if not referrer:
        return None
    host = urlparse(referrer).hostname
    if not host:
        return None
    host = host.lower().rstrip(".")
    return host[:255] or None
