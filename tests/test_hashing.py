"""Visitor identity must be stable within a day and unlinkable across days."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone

import pytest

from pulse.errors import ConfigError
from pulse.hashing import (
    VISITOR_HASH_HEX_LENGTH,
    coarsen_viewport,
    daily_salt,
    utc_day,
    visitor_hash,
)
from tests.helpers import moment

SECRET = "unit-test-secret-0123456789abcdef"
IP = "203.0.113.7"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118 Safari/537.36"
HEX32 = re.compile(r"^[a-f0-9]{32}$")


def hash_at(moment_value, *, site="site_a", ip=IP, ua=UA, lang="en-US", viewport="1440x900"):
    return visitor_hash(
        secret=SECRET,
        site_id=site,
        occurred_at=moment_value,
        client_ip=ip,
        user_agent=ua,
        language=lang,
        viewport=viewport,
    )


def test_hash_is_deterministic_within_a_day() -> None:
    first = hash_at(moment(2021, 10, 7, 8, 30))
    second = hash_at(moment(2021, 10, 7, 23, 59))
    assert first == second
    assert HEX32.match(first)
    assert len(first) == VISITOR_HASH_HEX_LENGTH


def test_hash_rotates_at_utc_midnight() -> None:
    before = hash_at(moment(2021, 10, 7, 23, 59))
    after = hash_at(moment(2021, 10, 8, 0, 0))
    assert before != after


def test_hash_is_scoped_to_the_site() -> None:
    when = moment(2021, 10, 7, 12)
    assert hash_at(when, site="site_a") != hash_at(when, site="site_b")


def test_hash_depends_on_every_coarse_signal() -> None:
    when = moment(2021, 10, 7, 12)
    baseline = hash_at(when)
    assert hash_at(when, ip="203.0.113.8") != baseline
    assert hash_at(when, ua=UA + " Edg/118") != baseline
    assert hash_at(when, lang="de-DE") != baseline
    assert hash_at(when, viewport="800x600") != baseline


def test_hash_never_embeds_the_raw_ip() -> None:
    digest = hash_at(moment(2021, 10, 7, 12))
    assert IP not in digest
    assert digest.islower()


def test_missing_secret_is_rejected() -> None:
    with pytest.raises(ConfigError):
        daily_salt("", "site_a", "2021-10-07")
    with pytest.raises(ConfigError):
        visitor_hash(
            secret="",
            site_id="site_a",
            occurred_at=moment(2021, 10, 7),
            client_ip=IP,
            user_agent=UA,
        )


def test_salt_is_daily_and_per_site() -> None:
    first = daily_salt(SECRET, "site_a", "2021-10-07")
    assert first == daily_salt(SECRET, "site_a", "2021-10-07")
    assert first != daily_salt(SECRET, "site_a", "2021-10-08")
    assert first != daily_salt(SECRET, "site_b", "2021-10-07")
    assert len(first) == 32


def test_utc_day_normalizes_timezones() -> None:
    assert utc_day(moment(2021, 10, 8, 0, 30)) == "2021-10-08"
    shifted = datetime(2021, 10, 8, 1, 0, tzinfo=timezone(timedelta(hours=5)))
    assert utc_day(shifted) == "2021-10-07"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1440x900", "1400x800"),
        ("1920x1080", "1800x1000"),
        ("199x199", "0x0"),
        ("garbage", "0x0"),
        (None, "0x0"),
        ("0x0", "0x0"),
    ],
)
def test_viewport_is_coarsened(value, expected) -> None:
    assert coarsen_viewport(value) == expected


def test_day_boundary_within_window_uses_the_event_time() -> None:
    late = datetime(2021, 10, 7, 23, 59, 59, tzinfo=UTC)
    edge = late + timedelta(seconds=1)
    assert utc_day(late) == "2021-10-07"
    assert utc_day(edge) == "2021-10-08"
