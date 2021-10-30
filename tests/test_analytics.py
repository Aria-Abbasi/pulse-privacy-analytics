"""Analytics correctness: buckets, sessions, bounce, funnels and SQL builders."""

from __future__ import annotations

import pytest

from pulse.analytics import sql
from pulse.errors import ValidationError
from pulse.service import PulseService
from tests.helpers import epoch_ms, make_event, moment, seed

BASE = moment(2021, 10, 1, 12)


async def make_site(service: PulseService, domain: str = "docs.example.com"):
    return await service.database.create_site(name="Docs", domain=domain)


async def test_summary_and_sessions(service: PulseService) -> None:
    site = await make_site(service)
    site_id = site["id"]
    t0 = epoch_ms(BASE)
    rows = [
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0),
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0 + 600_000),
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0 + 600_000 + 2_100_000),
        make_event(site_id, visitor="b" * 32, occurred_at_ms=t0 + 1_200_000),
    ]
    await seed(service, rows)
    summary = await service.analytics.summary(
        site_id, epoch_ms(moment(2021, 10, 1)), epoch_ms(moment(2021, 10, 3))
    )
    assert summary["pageviews"] == 4
    assert summary["visitors"] == 2
    assert summary["sessions"] == 3
    assert summary["bounces"] == 2
    assert summary["bounce_rate"] == pytest.approx(0.6667, abs=1e-4)
    assert summary["avg_session_duration_s"] == pytest.approx(200.0, abs=0.01)
    assert summary["median_session_duration_s"] == pytest.approx(0.0, abs=0.01)
    assert summary["pages_per_session"] == pytest.approx(1.3333, abs=1e-4)


async def test_session_gap_threshold_is_thirty_minutes(service: PulseService) -> None:
    site = await make_site(service, "gap.example.com")
    site_id = site["id"]
    t0 = epoch_ms(BASE)
    rows = [
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0),
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0 + 1_799_000),
    ]
    await seed(service, rows)
    summary = await service.analytics.summary(
        site_id, epoch_ms(moment(2021, 10, 1)), epoch_ms(moment(2021, 10, 3))
    )
    assert summary["sessions"] == 1
    rows = [
        make_event(site_id, visitor="c" * 32, occurred_at_ms=t0),
        make_event(site_id, visitor="c" * 32, occurred_at_ms=t0 + 1_801_000),
    ]
    await seed(service, rows)
    summary = await service.analytics.summary(
        site_id, epoch_ms(moment(2021, 10, 1)), epoch_ms(moment(2021, 10, 3))
    )
    assert summary["sessions"] == 3


async def test_timeseries_zero_fills_each_bucket(service: PulseService) -> None:
    site = await make_site(service, "buckets.example.com")
    site_id = site["id"]
    day_one = epoch_ms(moment(2021, 10, 1, 9))
    day_two = epoch_ms(moment(2021, 10, 2, 9))
    rows = [
        make_event(site_id, visitor="a" * 32, occurred_at_ms=day_one),
        make_event(site_id, visitor="b" * 32, occurred_at_ms=day_one + 3_600_000),
        make_event(site_id, visitor="a" * 32, occurred_at_ms=day_two, kind="event", name="signup"),
        make_event(site_id, visitor="c" * 32, occurred_at_ms=day_two + 60_000),
    ]
    await seed(service, rows)
    series = await service.analytics.timeseries(
        site_id, epoch_ms(moment(2021, 10, 1)), epoch_ms(moment(2021, 10, 3)), "day"
    )
    buckets = series["buckets"]
    assert len(buckets) == 2
    assert [bucket["pageviews"] for bucket in buckets] == [2, 1]
    assert [bucket["events"] for bucket in buckets] == [0, 1]
    assert [bucket["visitors"] for bucket in buckets] == [2, 2]
    assert buckets[0]["bucket_start"] == "2021-10-01T00:00:00Z"


async def test_hourly_buckets_and_range_guard(service: PulseService) -> None:
    site = await make_site(service, "hours.example.com")
    start = epoch_ms(moment(2021, 10, 1))
    end = epoch_ms(moment(2021, 10, 1, 3))
    series = await service.analytics.timeseries(site["id"], start, end, "hour")
    assert len(series["buckets"]) == 3
    with pytest.raises(ValidationError):
        await service.analytics.timeseries(
            site["id"], epoch_ms(moment(2020, 1, 1)), epoch_ms(moment(2021, 1, 1)), "hour"
        )


async def test_top_pages_referrers_and_events(service: PulseService) -> None:
    site = await make_site(service, "top.example.com")
    site_id = site["id"]
    start = epoch_ms(moment(2021, 10, 1))
    end = epoch_ms(moment(2021, 10, 3))
    timestamp = epoch_ms(BASE)
    rows = [
        make_event(site_id, visitor="a" * 32, occurred_at_ms=timestamp, path="/"),
        make_event(site_id, visitor="b" * 32, occurred_at_ms=timestamp, path="/"),
        make_event(
            site_id,
            visitor="c" * 32,
            occurred_at_ms=timestamp,
            path="/",
            referrer_host="news.example",
        ),
        make_event(
            site_id,
            visitor="a" * 32,
            occurred_at_ms=timestamp,
            path="/pricing",
            referrer_host="news.example",
        ),
        make_event(
            site_id,
            visitor="a" * 32,
            occurred_at_ms=timestamp,
            kind="event",
            name="signup",
        ),
        make_event(
            site_id,
            visitor="b" * 32,
            occurred_at_ms=timestamp,
            kind="event",
            name="signup",
        ),
        make_event(
            site_id,
            visitor="c" * 32,
            occurred_at_ms=timestamp,
            kind="event",
            name="share",
        ),
    ]
    await seed(service, rows)
    pages = await service.analytics.top_pages(site_id, start, end, 10)
    assert [row["key"] for row in pages["rows"]] == ["/", "/pricing"]
    assert [row["views"] for row in pages["rows"]] == [3, 1]
    assert pages["rows"][0]["share"] == pytest.approx(0.75, abs=1e-4)

    referrers = await service.analytics.top_referrers(site_id, start, end, 10)
    assert referrers["rows"][0]["key"] == "direct"
    assert referrers["rows"][0]["share"] == pytest.approx(0.5, abs=1e-4)

    events = await service.analytics.top_events(site_id, start, end, 10)
    assert [row["key"] for row in events["rows"]] == ["signup", "share"]
    assert events["rows"][0]["share"] == pytest.approx(0.6667, abs=1e-4)

    browsers = await service.analytics.browsers(site_id, start, end, 10)
    assert browsers["rows"][0]["key"] == "chrome"
    with pytest.raises(ValidationError):
        await service.analytics.top_pages(site_id, start, end, 0)


async def test_funnel_conversion_and_dropoff(service: PulseService) -> None:
    site = await make_site(service, "funnel.example.com")
    site_id = site["id"]
    t0 = epoch_ms(BASE)
    rows = [
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0, path="/"),
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0 + 300_000, kind="event", name="signup"),
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0 + 360_000, path="/welcome"),
        make_event(site_id, visitor="b" * 32, occurred_at_ms=t0, path="/"),
        make_event(site_id, visitor="b" * 32, occurred_at_ms=t0 + 7_200_000, kind="event", name="signup"),
        make_event(site_id, visitor="c" * 32, occurred_at_ms=t0 + 60_000, kind="event", name="signup"),
        make_event(site_id, visitor="d" * 32, occurred_at_ms=t0, path="/"),
        make_event(site_id, visitor="d" * 32, occurred_at_ms=t0, kind="event", name="signup"),
        make_event(site_id, visitor="e" * 32, occurred_at_ms=t0 + 60_000, kind="event", name="signup"),
        make_event(site_id, visitor="e" * 32, occurred_at_ms=t0 + 120_000, path="/"),
    ]
    await seed(service, rows)
    start = epoch_ms(moment(2021, 10, 1))
    end = epoch_ms(moment(2021, 10, 3))
    steps = [
        {"kind": "pageview", "value": "/"},
        {"kind": "event", "value": "signup"},
    ]
    result = await service.analytics.funnel(site_id, start, end, steps, window_minutes=60)
    assert result["entry_visitors"] == 4
    assert result["converted_visitors"] == 1
    assert result["conversion_rate"] == pytest.approx(0.25, abs=1e-4)
    assert result["steps"][0]["visitors"] == 4
    assert result["steps"][1]["dropoff"] == pytest.approx(0.75, abs=1e-4)
    assert result["steps"][1]["dropped"] == 3

    wider = await service.analytics.funnel(site_id, start, end, steps, window_minutes=180)
    assert wider["converted_visitors"] == 2

    three = await service.analytics.funnel(
        site_id,
        start,
        end,
        steps + [{"kind": "pageview", "value": "/welcome"}],
        window_minutes=60,
    )
    assert three["converted_visitors"] == 1
    assert three["steps"][2]["step_conversion"] == pytest.approx(1.0, abs=1e-4)

    empty = await service.analytics.funnel(
        site_id,
        start,
        end,
        [{"kind": "pageview", "value": "/missing"}, {"kind": "event", "value": "signup"}],
        window_minutes=60,
    )
    assert empty["entry_visitors"] == 0
    assert empty["conversion_rate"] == 0.0
    assert empty["steps"][0]["dropoff"] == 0.0
    assert empty["steps"][1]["dropoff"] == 1.0


async def test_funnel_requires_ordered_steps(service: PulseService) -> None:
    site = await make_site(service, "order.example.com")
    start = epoch_ms(moment(2021, 10, 1))
    end = epoch_ms(moment(2021, 10, 3))
    t0 = epoch_ms(BASE)
    site_id = site["id"]
    rows = [
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0, kind="event", name="signup"),
        make_event(site_id, visitor="a" * 32, occurred_at_ms=t0 + 1000, path="/"),
    ]
    await seed(service, rows)
    result = await service.analytics.funnel(
        site_id, start, end, [{"kind": "pageview", "value": "/"}, {"kind": "event", "value": "signup"}]
    )
    assert result["entry_visitors"] == 1
    assert result["converted_visitors"] == 0


def test_sql_builders_are_parameterized_and_dialect_neutral() -> None:
    query = sql.funnel_sql(
        [
            {"kind": "pageview", "value": "/"},
            {"kind": "event", "value": "signup"},
            {"kind": "pageview", "value": "/welcome"},
        ]
    )
    assert "step_0 AS" in query
    assert "step_2 AS" in query
    assert "path = :value_0" in query
    assert "name = :value_1" in query
    assert ":window_ms" in query
    assert "GROUP BY" in query
    assert "86400" in sql.bucket_expression("day")
    assert "3600" in sql.bucket_expression("hour")
    assert "604800" in sql.bucket_expression("week")
    assert "LAG(occurred_at_ms)" in sql.session_summary_sql()
    assert ":timeout_ms" in sql.session_summary_sql()
    assert "LIMIT :limit" in sql.top_pages_sql()
    with pytest.raises(ValueError):
        sql.funnel_sql([{"kind": "pageview", "value": "/"}])
    with pytest.raises(ValueError):
        sql.bucket_expression("month")
