"""Read-side analytics: buckets, uniques, bounce, sessions and funnels."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from pulse.analytics import sql
from pulse.errors import StorageError, ValidationError
from pulse.logging import get_logger
from pulse.storage import Database, to_iso

LOGGER = get_logger(__name__)


def _ratio(numerator: float, denominator: float) -> float:
    if not denominator:
        return 0.0
    return round(numerator / denominator, 4)


class Analytics:
    """All dashboard queries. Every method returns plain, JSON-ready dictionaries."""

    def __init__(self, database: Database, *, session_timeout_ms: int = 1_800_000) -> None:
        self.database = database
        self.session_timeout_ms = session_timeout_ms

    def _params(self, site_id: str, start_ms: int, end_ms: int) -> dict[str, Any]:
        return {"site_id": site_id, "start_ms": start_ms, "end_ms": end_ms}

    async def _mappings(self, query: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            async with self.database.engine.connect() as conn:
                rows = (await conn.execute(text(query), params)).mappings().all()
        except SQLAlchemyError as exc:
            LOGGER.error("analytics_query_failed", extra={"fields": {"error": str(exc)}})
            raise StorageError("Unable to read analytics data") from exc
        return [dict(row) for row in rows]

    async def _single(self, query: str, params: dict[str, Any]) -> dict[str, Any]:
        rows = await self._mappings(query, params)
        return rows[0] if rows else {}

    async def summary(self, site_id: str, start_ms: int, end_ms: int) -> dict[str, Any]:
        params = self._params(site_id, start_ms, end_ms)
        totals = await self._single(sql.totals_sql(), params)
        sessions = await self._single(
            sql.session_summary_sql(), {**params, "timeout_ms": self.session_timeout_ms}
        )
        median = await self._single(
            sql.session_median_sql(), {**params, "timeout_ms": self.session_timeout_ms}
        )
        pageviews = int(totals.get("pageviews") or 0)
        events = int(totals.get("events") or 0)
        session_count = int(sessions.get("sessions") or 0)
        bounces = int(sessions.get("bounces") or 0)
        avg_ms = float(sessions.get("avg_duration_ms") or 0.0)
        median_ms = float(median.get("median_duration_ms") or 0.0)
        return {
            "site_id": site_id,
            "start": to_iso(start_ms),
            "end": to_iso(end_ms),
            "pageviews": pageviews,
            "visitors": int(totals.get("visitors") or 0),
            "sessions": session_count,
            "bounces": bounces,
            "bounce_rate": _ratio(bounces, session_count),
            "avg_session_duration_s": round(avg_ms / 1000.0, 2),
            "median_session_duration_s": round(median_ms / 1000.0, 2),
            "events": events,
            "pages_per_session": _ratio(pageviews, session_count),
        }

    async def timeseries(
        self, site_id: str, start_ms: int, end_ms: int, interval: str
    ) -> dict[str, Any]:
        try:
            seconds = sql.bucket_seconds(interval)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        bucket_count = math.ceil((end_ms - start_ms) / 1000 / seconds)
        if bucket_count > sql.MAX_BUCKETS:
            raise ValidationError(
                f"{bucket_count} buckets requested; the maximum is {sql.MAX_BUCKETS}. "
                "Use a coarser interval."
            )
        rows = await self._mappings(sql.timeseries_sql(interval), self._params(site_id, start_ms, end_ms))
        keyed = {int(row["bucket_s"]): row for row in rows}
        first = (start_ms // 1000 // seconds) * seconds
        last = ((end_ms - 1) // 1000 // seconds) * seconds
        buckets: list[dict[str, Any]] = []
        cursor = first
        while cursor <= last:
            row = keyed.get(cursor)
            buckets.append(
                {
                    "bucket_start": to_iso(cursor * 1000),
                    "pageviews": int(row["pageviews"]) if row else 0,
                    "visitors": int(row["visitors"]) if row else 0,
                    "events": int(row["events"]) if row else 0,
                }
            )
            cursor += seconds
        return {
            "site_id": site_id,
            "start": to_iso(start_ms),
            "end": to_iso(end_ms),
            "interval": interval,
            "buckets": buckets,
        }

    async def top_pages(
        self, site_id: str, start_ms: int, end_ms: int, limit: int = 10
    ) -> dict[str, Any]:
        return await self._top(sql.top_pages_sql(), site_id, start_ms, end_ms, limit)

    async def top_referrers(
        self, site_id: str, start_ms: int, end_ms: int, limit: int = 10
    ) -> dict[str, Any]:
        return await self._top(sql.top_referrers_sql(), site_id, start_ms, end_ms, limit)

    async def top_events(
        self, site_id: str, start_ms: int, end_ms: int, limit: int = 10
    ) -> dict[str, Any]:
        return await self._top(sql.top_events_sql(), site_id, start_ms, end_ms, limit)

    async def browsers(
        self, site_id: str, start_ms: int, end_ms: int, limit: int = 10
    ) -> dict[str, Any]:
        return await self._top(sql.browsers_sql(), site_id, start_ms, end_ms, limit)

    async def _top(
        self, query: str, site_id: str, start_ms: int, end_ms: int, limit: int
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise ValidationError("limit must be between 1 and 100")
        params = {**self._params(site_id, start_ms, end_ms), "limit": limit}
        rows = await self._mappings(query, params)
        return {
            "site_id": site_id,
            "start": to_iso(start_ms),
            "end": to_iso(end_ms),
            "rows": [
                {
                    "key": str(row["key"]),
                    "views": int(row["views"]),
                    "visitors": int(row["visitors"]),
                    "share": round(float(row["share"] or 0.0), 4),
                }
                for row in rows
            ],
        }

    async def funnel(
        self,
        site_id: str,
        start_ms: int,
        end_ms: int,
        steps: Sequence[dict[str, str]],
        *,
        window_minutes: int = 1440,
    ) -> dict[str, Any]:
        if len(steps) < 2:
            raise ValidationError("a funnel needs at least two steps")
        if not 1 <= window_minutes <= 10080:
            raise ValidationError("window_minutes must be between 1 and 10080")
        params: dict[str, Any] = {
            **self._params(site_id, start_ms, end_ms),
            "window_ms": window_minutes * 60 * 1000,
        }
        for index, step in enumerate(steps):
            kind = step["kind"]
            value = step["value"]
            if kind not in {"pageview", "event"}:
                raise ValidationError(f"unsupported funnel step kind: {kind}")
            params[f"kind_{index}"] = kind
            params[f"value_{index}"] = value
        query = sql.funnel_sql(list(steps))
        row = await self._single(query, params)
        counts = [int(row.get(f"step_{index}") or 0) for index in range(len(steps))]
        results: list[dict[str, Any]] = []
        for index, step in enumerate(steps):
            count = counts[index]
            if index == 0:
                conversion_from_first = 1.0 if count else 0.0
                step_conversion = 1.0 if count else 0.0
                dropped = 0
                dropoff = 0.0
            else:
                conversion_from_first = _ratio(count, counts[0])
                step_conversion = _ratio(count, counts[index - 1])
                dropped = max(counts[index - 1] - count, 0)
                dropoff = round(1.0 - step_conversion, 4) if count else 1.0
            results.append(
                {
                    "index": index,
                    "kind": step["kind"],
                    "value": step["value"],
                    "visitors": count,
                    "conversion_from_first": conversion_from_first,
                    "step_conversion": step_conversion,
                    "dropoff": dropoff,
                    "dropped": dropped,
                }
            )
        return {
            "site_id": site_id,
            "start": to_iso(start_ms),
            "end": to_iso(end_ms),
            "window_minutes": window_minutes,
            "steps": results,
            "entry_visitors": counts[0],
            "converted_visitors": counts[-1],
            "conversion_rate": _ratio(counts[-1], counts[0]),
        }
