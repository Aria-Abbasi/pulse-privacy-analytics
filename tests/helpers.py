"""Shared fixtures and event builders for the test suite."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pulse.service import PulseService

UTC = UTC


def moment(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def epoch_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


def make_event(
    site_id: str,
    *,
    visitor: str,
    occurred_at_ms: int,
    kind: str = "pageview",
    path: str = "/",
    name: str | None = None,
    referrer_host: str | None = None,
    browser: str = "chrome",
    os_name: str = "linux",
    received_at_ms: int | None = None,
    props_json: str | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    """Build a fully shaped events row (all columns, no defaults in SQL)."""
    digest = visitor if len(visitor) == 32 else visitor.ljust(32, "0")[:32]
    return {
        "id": event_id or f"{site_id}:{digest[:8]}-{occurred_at_ms}-{kind}-{path}",
        "site_id": site_id,
        "kind": kind,
        "path": path,
        "name": name,
        "referrer_host": referrer_host,
        "utm_source": None,
        "utm_medium": None,
        "utm_campaign": None,
        "visitor_hash": digest,
        "browser": browser,
        "os": os_name,
        "viewport_bucket": "1400x900",
        "language": "en-us",
        "occurred_at_ms": occurred_at_ms,
        "received_at_ms": occurred_at_ms if received_at_ms is None else received_at_ms,
        "props_json": props_json,
    }


async def seed(service: PulseService, rows: list[dict[str, Any]]) -> int:
    return await service.database.insert_events(rows)
