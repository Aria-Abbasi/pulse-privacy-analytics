"""Payload, site and funnel validation plus date-range parsing."""

from __future__ import annotations

import pytest
from pydantic import ValidationError as PydanticValidationError

from pulse.errors import ValidationError
from pulse.schemas import CollectPayload, FunnelStep, SiteCreate, SiteUpdate
from pulse.timeparse import parse_moment, resolve_range
from tests.helpers import moment

SITE_KEY = "pk_" + "a" * 24


def payload(**overrides):
    base = {
        "site": SITE_KEY,
        "kind": "pageview",
        "path": "/pricing",
        "referrer": "https://news.example/story?id=1",
        "viewport": "1440x900",
        "lang": "en-US",
    }
    base.update(overrides)
    return CollectPayload.model_validate(base)


def test_pageview_payload_is_accepted() -> None:
    parsed = payload()
    assert parsed.kind == "pageview"
    assert parsed.utm.source is None


def test_custom_event_requires_a_name() -> None:
    with pytest.raises(PydanticValidationError):
        payload(kind="event")
    parsed = payload(kind="event", name="signup", props={"plan": "pro", "seats": 3})
    assert parsed.name == "signup"
    assert parsed.props["seats"] == 3


def test_pageview_rejects_an_event_name() -> None:
    with pytest.raises(PydanticValidationError):
        payload(name="signup")


@pytest.mark.parametrize(
    "path",
    ["pricing", "/bad path", "/line\nbreak", "/back\\slash", ""],
)
def test_invalid_paths_are_rejected(path: str) -> None:
    with pytest.raises(PydanticValidationError):
        payload(path=path)


@pytest.mark.parametrize(
    "referrer",
    ["javascript:alert(1)", "data:text/html,hello", "/relative", "ftp://example.com/x"],
)
def test_non_http_referrers_are_rejected(referrer: str) -> None:
    with pytest.raises(PydanticValidationError):
        payload(referrer=referrer)


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(PydanticValidationError):
        payload(unexpected="value")


def test_props_are_bounded() -> None:
    with pytest.raises(PydanticValidationError):
        payload(kind="event", name="signup", props={"Bad-Key": 1})
    with pytest.raises(PydanticValidationError):
        payload(kind="event", name="signup", props={"long": "x" * 200})
    many = {f"key_{index}": index for index in range(20)}
    with pytest.raises(PydanticValidationError):
        payload(kind="event", name="signup", props=many)


def test_site_key_must_use_the_public_prefix() -> None:
    with pytest.raises(PydanticValidationError):
        payload(site="not-a-key")


def test_site_create_normalizes_origins_and_rejects_paths() -> None:
    site = SiteCreate(
        name="Docs",
        domain="Docs.Example.com",
        allowed_origins=["https://docs.example.com/", "https://docs.example.com"],
    )
    assert site.domain == "docs.example.com"
    assert site.allowed_origins == ["https://docs.example.com"]
    with pytest.raises(PydanticValidationError):
        SiteCreate(name="Docs", domain="https://docs.example.com/path")
    with pytest.raises(PydanticValidationError):
        SiteCreate(name="Docs", domain="docs.example.com", allowed_origins=["docs.example.com"])


def test_site_update_allows_partial_changes() -> None:
    update = SiteUpdate(name="Renamed")
    assert update.name == "Renamed"
    assert update.domain is None
    with pytest.raises(PydanticValidationError):
        SiteUpdate(archived="not-a-boolean")


def test_funnel_steps_validate_their_shape() -> None:
    assert FunnelStep(kind="pageview", value="/pricing").value == "/pricing"
    assert FunnelStep(kind="event", value="signup").value == "signup"
    with pytest.raises(PydanticValidationError):
        FunnelStep(kind="pageview", value="pricing")
    with pytest.raises(PydanticValidationError):
        FunnelStep(kind="event", value="/pricing")


def test_parse_moment_supports_dates_and_instants() -> None:
    assert parse_moment("2021-10-07") == int(moment(2021, 10, 7).timestamp() * 1000)
    assert parse_moment("2021-10-07", end_of_day=True) == int(
        moment(2021, 10, 8).timestamp() * 1000
    )
    assert parse_moment("2021-10-07T12:30:00Z") == int(
        moment(2021, 10, 7, 12, 30).timestamp() * 1000
    )
    with pytest.raises(ValidationError):
        parse_moment("not-a-date")


def test_resolve_range_enforces_order_and_size() -> None:
    now_ms = int(moment(2021, 10, 10).timestamp() * 1000)
    start, end = resolve_range("2021-10-01", "2021-10-07", now_ms=now_ms)
    assert end - start == 7 * 86400000
    with pytest.raises(ValidationError):
        resolve_range("2021-10-08", "2021-10-01", now_ms=now_ms)
    with pytest.raises(ValidationError):
        resolve_range("2020-01-01", "2021-10-01", now_ms=now_ms)
    with pytest.raises(ValidationError):
        resolve_range(None, "2022-01-01", now_ms=now_ms)
    default_start, default_end = resolve_range(None, None, now_ms=now_ms)
    assert default_end == now_ms
    assert default_end - default_start == 7 * 86400000
