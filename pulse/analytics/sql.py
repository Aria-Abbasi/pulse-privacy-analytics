"""SQL builders for the analytics dashboard.

All statements are dialect neutral: timestamps are epoch milliseconds and bucket arithmetic
is integer division, which PostgreSQL and SQLite both evaluate identically. Parameter
placeholders are named (:site_id, ...) and every value is bound, never interpolated.
"""

from __future__ import annotations

from typing import Final

INTERVALS: Final[dict[str, int]] = {"hour": 3600, "day": 86400, "week": 604800}
MAX_BUCKETS: Final[int] = 5000

BASE_FILTER: Final[str] = (
    "site_id = :site_id AND occurred_at_ms >= :start_ms AND occurred_at_ms < :end_ms"
)


def bucket_seconds(interval: str) -> int:
    try:
        return INTERVALS[interval]
    except KeyError as exc:
        raise ValueError(f"unsupported interval: {interval}") from exc


def bucket_expression(interval: str) -> str:
    seconds = bucket_seconds(interval)
    return f"(occurred_at_ms / 1000 / {seconds}) * {seconds}"


def timeseries_sql(interval: str) -> str:
    expression = bucket_expression(interval)
    return f"""
        SELECT {expression} AS bucket_s,
               SUM(CASE WHEN kind = 'pageview' THEN 1 ELSE 0 END) AS pageviews,
               COUNT(DISTINCT visitor_hash) AS visitors,
               SUM(CASE WHEN kind = 'event' THEN 1 ELSE 0 END) AS events
        FROM events
        WHERE {BASE_FILTER}
        GROUP BY {expression}
        ORDER BY bucket_s ASC
    """


def totals_sql() -> str:
    return f"""
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN kind = 'pageview' THEN 1 ELSE 0 END) AS pageviews,
               SUM(CASE WHEN kind = 'event' THEN 1 ELSE 0 END) AS events,
               COUNT(DISTINCT visitor_hash) AS visitors
        FROM events
        WHERE {BASE_FILTER}
    """


SESSION_CTE: Final[str] = """
    WITH ordered AS (
        SELECT visitor_hash AS visitor_id, occurred_at_ms,
               LAG(occurred_at_ms) OVER (
                   PARTITION BY visitor_hash ORDER BY occurred_at_ms
               ) AS prev_ts
        FROM events
        WHERE site_id = :site_id
          AND occurred_at_ms >= :start_ms
          AND occurred_at_ms < :end_ms
          AND kind = 'pageview'
    ),
    marked AS (
        SELECT visitor_id, occurred_at_ms,
               CASE
                   WHEN prev_ts IS NULL OR occurred_at_ms - prev_ts > :timeout_ms THEN 1
                   ELSE 0
               END AS is_new
        FROM ordered
    ),
    sessioned AS (
        SELECT visitor_id, occurred_at_ms,
               SUM(is_new) OVER (
                   PARTITION BY visitor_id ORDER BY occurred_at_ms
                   ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
               ) AS session_no
        FROM marked
    ),
    sessions AS (
        SELECT visitor_id, session_no,
               MIN(occurred_at_ms) AS started_ms,
               MAX(occurred_at_ms) AS ended_ms,
               COUNT(*) AS pageviews
        FROM sessioned
        GROUP BY visitor_id, session_no
    )
"""


def session_summary_sql() -> str:
    return SESSION_CTE + """
        SELECT COUNT(*) AS sessions,
               COALESCE(SUM(CASE WHEN pageviews = 1 THEN 1 ELSE 0 END), 0) AS bounces,
               COALESCE(AVG(ended_ms - started_ms), 0) AS avg_duration_ms
        FROM sessions
    """


def session_median_sql() -> str:
    return SESSION_CTE + """
        SELECT COALESCE(AVG(duration_ms), 0) AS median_duration_ms
        FROM (
            SELECT ended_ms - started_ms AS duration_ms,
                   ROW_NUMBER() OVER (ORDER BY ended_ms - started_ms) AS rn,
                   COUNT(*) OVER () AS total
            FROM sessions
        ) ranked
        WHERE rn IN ((total + 1) / 2, (total + 2) / 2)
    """


def top_pages_sql() -> str:
    return f"""
        WITH aggregated AS (
            SELECT path AS key, COUNT(*) AS views,
                   COUNT(DISTINCT visitor_hash) AS visitors
            FROM events
            WHERE {BASE_FILTER} AND kind = 'pageview'
            GROUP BY path
        )
        SELECT key, views, visitors,
               CASE WHEN total = 0 THEN 0 ELSE views * 1.0 / total END AS share
        FROM (SELECT aggregated.*, SUM(views) OVER () AS total FROM aggregated) scored
        ORDER BY views DESC, key ASC
        LIMIT :limit
    """


def top_referrers_sql() -> str:
    return f"""
        WITH aggregated AS (
            SELECT COALESCE(NULLIF(referrer_host, ''), 'direct') AS key,
                   COUNT(*) AS views,
                   COUNT(DISTINCT visitor_hash) AS visitors
            FROM events
            WHERE {BASE_FILTER} AND kind = 'pageview'
            GROUP BY COALESCE(NULLIF(referrer_host, ''), 'direct')
        )
        SELECT key, views, visitors,
               CASE WHEN total = 0 THEN 0 ELSE views * 1.0 / total END AS share
        FROM (SELECT aggregated.*, SUM(views) OVER () AS total FROM aggregated) scored
        ORDER BY views DESC, key ASC
        LIMIT :limit
    """


def top_events_sql() -> str:
    return f"""
        WITH aggregated AS (
            SELECT name AS key, COUNT(*) AS views,
                   COUNT(DISTINCT visitor_hash) AS visitors
            FROM events
            WHERE {BASE_FILTER} AND kind = 'event' AND name IS NOT NULL
            GROUP BY name
        )
        SELECT key, views, visitors,
               CASE WHEN total = 0 THEN 0 ELSE views * 1.0 / total END AS share
        FROM (SELECT aggregated.*, SUM(views) OVER () AS total FROM aggregated) scored
        ORDER BY views DESC, key ASC
        LIMIT :limit
    """


def browsers_sql() -> str:
    return f"""
        WITH aggregated AS (
            SELECT browser AS key, COUNT(*) AS views,
                   COUNT(DISTINCT visitor_hash) AS visitors
            FROM events
            WHERE {BASE_FILTER}
            GROUP BY browser
        )
        SELECT key, views, visitors,
               CASE WHEN total = 0 THEN 0 ELSE views * 1.0 / total END AS share
        FROM (SELECT aggregated.*, SUM(views) OVER () AS total FROM aggregated) scored
        ORDER BY views DESC, key ASC
        LIMIT :limit
    """


def step_predicate(index: int, kind: str) -> str:
    """Build the predicate for one funnel step, using its declared kind."""
    if kind == "pageview":
        return f"(e{index}.kind = :kind_{index} AND e{index}.path = :value_{index})"
    return f"(e{index}.kind = :kind_{index} AND e{index}.name = :value_{index})"


def funnel_sql(steps: list[dict[str, str]]) -> str:
    """Build a sequential funnel query.

    Step 0 defines the cohort and its entry time. Every later step must happen strictly
    after the previous step and no later than `window_ms` after entry, which is the
    conversion window. Counts are returned as step_0 .. step_N.
    """
    if len(steps) < 2:
        raise ValueError("a funnel needs at least two steps")
    ctes: list[str] = []
    first_kind = steps[0]["kind"]
    first_predicate = (
        "(kind = :kind_0 AND path = :value_0)"
        if first_kind == "pageview"
        else "(kind = :kind_0 AND name = :value_0)"
    )
    ctes.append(
        f"""
        step_0 AS (
            SELECT visitor_hash AS visitor_id, MIN(occurred_at_ms) AS ts
            FROM events
            WHERE {BASE_FILTER} AND {first_predicate}
            GROUP BY visitor_hash
        )
        """
    )
    for index in range(1, len(steps)):
        window_join = ""
        if index > 1:
            window_join = (
                f"JOIN step_0 ON step_0.visitor_id = e{index}.visitor_hash"
            )
        ctes.append(
            f"""
        step_{index} AS (
            SELECT e{index}.visitor_hash AS visitor_id, MIN(e{index}.occurred_at_ms) AS ts
            FROM events e{index}
            JOIN step_{index - 1} ON step_{index - 1}.visitor_id = e{index}.visitor_hash
            {window_join}
            WHERE e{index}.site_id = :site_id
              AND e{index}.occurred_at_ms >= :start_ms
              AND e{index}.occurred_at_ms < :end_ms
              AND {step_predicate(index, steps[index]["kind"])}
              AND e{index}.occurred_at_ms > step_{index - 1}.ts
              AND e{index}.occurred_at_ms <= step_0.ts + :window_ms
            GROUP BY e{index}.visitor_hash
        )
        """
        )
    projections = ", ".join(
        f"(SELECT COUNT(*) FROM step_{index}) AS step_{index}" for index in range(len(steps))
    )
    query = "WITH " + ",\n".join(ctes)
    query += "\nSELECT " + projections + "\n"
    return query
