"""Pydantic models for the public collection endpoint and the admin API."""

from __future__ import annotations

import re
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Scalar = str | int | float | bool

PATH_MAX = 1024
TITLE_MAX = 200
REFERRER_MAX = 2048
SITE_KEY_PATTERN = r"^pk_[a-z0-9]{16,48}$"
EVENT_NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$"
PROP_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOST_PATTERN = re.compile(rf"^(?:{HOST_LABEL}\.)*{HOST_LABEL}$")

STOP_CHARS = frozenset({chr(code) for code in range(0, 32)} | {"\x7f"})


class UtmParams(BaseModel):
    """The five standard UTM tags, truncated to a reporting-friendly length."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source: str | None = Field(default=None, max_length=64)
    medium: str | None = Field(default=None, max_length=64)
    campaign: str | None = Field(default=None, max_length=64)
    term: str | None = Field(default=None, max_length=64)
    content: str | None = Field(default=None, max_length=64)


class CollectPayload(BaseModel):
    """Body accepted by `POST /collect`.

    The tracker sends `text/plain` through `navigator.sendBeacon`, so the endpoint parses
    the JSON document itself rather than relying on a media-type parser.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    site: str = Field(pattern=SITE_KEY_PATTERN)
    kind: Literal["pageview", "event"]
    path: str = Field(min_length=1, max_length=PATH_MAX)
    name: str | None = Field(default=None, pattern=EVENT_NAME_PATTERN)
    referrer: str | None = Field(default=None, max_length=REFERRER_MAX)
    title: str | None = Field(default=None, max_length=TITLE_MAX)
    utm: UtmParams = Field(default_factory=UtmParams)
    viewport: str | None = Field(default=None, pattern=r"^\d{2,5}x\d{2,5}$")
    lang: str | None = Field(default=None, max_length=16)
    event_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")
    ts: int | None = Field(default=None, ge=0, le=4102444800000)
    props: dict[str, Scalar] = Field(default_factory=dict)

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("path must start with '/'")
        if any(char in STOP_CHARS for char in value):
            raise ValueError("path must not contain control characters")
        if " " in value:
            raise ValueError("path must be URL-encoded, spaces are not allowed")
        if "\\" in value:
            raise ValueError("path must not contain backslashes")
        return value

    @field_validator("referrer")
    @classmethod
    def _validate_referrer(cls, value: str | None) -> str | None:
        if not value:
            return None
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("referrer must be an absolute http(s) URL")
        return value

    @field_validator("props")
    @classmethod
    def _validate_props(cls, value: dict[str, Scalar]) -> dict[str, Scalar]:
        if len(value) > 16:
            raise ValueError("props may contain at most 16 entries")
        cleaned: dict[str, Scalar] = {}
        for key, item in value.items():
            if not PROP_KEY_PATTERN.match(key):
                raise ValueError(
                    "prop keys must be lowercase snake_case with at most 32 characters"
                )
            if isinstance(item, str) and len(item) > 128:
                raise ValueError("prop string values may contain at most 128 characters")
            if isinstance(item, float) and not item == item:
                raise ValueError("prop numbers must be finite")
            cleaned[key] = item
        return cleaned

    @model_validator(mode="after")
    def _validate_kind(self) -> CollectPayload:
        if self.kind == "event" and not self.name:
            raise ValueError("custom events require a name")
        if self.kind == "pageview" and self.name:
            raise ValueError("pageviews must not carry an event name")
        return self


ORIGIN_PATTERN = re.compile(r"^https?://[a-z0-9.-]+(:\d{2,5})?$")


def _clean_origins(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    for value in values:
        origin = value.strip().lower().rstrip("/")
        if not ORIGIN_PATTERN.match(origin):
            raise ValueError("origins must look like https://example.com")
        if origin not in cleaned:
            cleaned.append(origin)
    if len(cleaned) > 20:
        raise ValueError("at most 20 allowed origins are supported")
    return cleaned


class SiteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=80)
    domain: str = Field(min_length=1, max_length=255)
    allowed_origins: list[str] = Field(default_factory=list)

    @field_validator("allowed_origins")
    @classmethod
    def _validate_origins(cls, values: list[str]) -> list[str]:
        return _clean_origins(values)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        if any(char in STOP_CHARS for char in value):
            raise ValueError("name must not contain control characters")
        return value

    @field_validator("domain")
    @classmethod
    def _clean_domain(cls, value: str) -> str:
        host = value.strip().lower()
        if "://" in host or "/" in host or " " in host:
            raise ValueError("domain must be a bare hostname such as example.com")
        if not HOST_PATTERN.match(host):
            raise ValueError("domain is not a valid hostname")
        return host


class SiteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=80)
    domain: str | None = Field(default=None, min_length=1, max_length=255)
    allowed_origins: list[str] | None = None
    archived: bool | None = None

    @field_validator("allowed_origins")
    @classmethod
    def _validate_origins(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        return _clean_origins(values)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str | None) -> str | None:
        if value is not None and any(char in STOP_CHARS for char in value):
            raise ValueError("name must not contain control characters")
        return value

    @field_validator("domain")
    @classmethod
    def _clean_domain(cls, value: str | None) -> str | None:
        if value is None:
            return None
        host = value.strip().lower()
        if "://" in host or "/" in host or " " in host:
            raise ValueError("domain must be a bare hostname such as example.com")
        if not HOST_PATTERN.match(host):
            raise ValueError("domain is not a valid hostname")
        return host


class FunnelStep(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["pageview", "event"]
    value: str = Field(min_length=1, max_length=PATH_MAX)

    @model_validator(mode="after")
    def _validate_step(self) -> FunnelStep:
        if self.kind == "pageview":
            if not self.value.startswith("/") or " " in self.value:
                raise ValueError("pageview funnel steps require an absolute path")
        elif not re.match(EVENT_NAME_PATTERN, self.value):
            raise ValueError("event funnel steps require a valid event name")
        return self


class FunnelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: Annotated[list[FunnelStep], Field(min_length=2, max_length=6)]
    window_minutes: int = Field(default=1440, ge=1, le=10080)


class SummaryResponse(BaseModel):
    site_id: str
    start: str
    end: str
    pageviews: int
    visitors: int
    sessions: int
    bounces: int
    bounce_rate: float
    avg_session_duration_s: float
    median_session_duration_s: float
    events: int
    pages_per_session: float


class BucketPoint(BaseModel):
    bucket_start: str
    pageviews: int
    visitors: int
    events: int


class TimeseriesResponse(BaseModel):
    site_id: str
    start: str
    end: str
    interval: Literal["hour", "day", "week"]
    buckets: list[BucketPoint]


class TopRow(BaseModel):
    key: str
    views: int
    visitors: int
    share: float


class TopResponse(BaseModel):
    site_id: str
    start: str
    end: str
    rows: list[TopRow]


class FunnelStepResult(BaseModel):
    index: int
    kind: Literal["pageview", "event"]
    value: str
    visitors: int
    conversion_from_first: float
    step_conversion: float
    dropoff: float
    dropped: int


class FunnelResponse(BaseModel):
    site_id: str
    start: str
    end: str
    window_minutes: int
    steps: list[FunnelStepResult]
    entry_visitors: int
    converted_visitors: int
    conversion_rate: float


class SiteOut(BaseModel):
    id: str
    name: str
    domain: str
    public_key: str
    allowed_origins: list[str] = Field(default_factory=list)
    archived: bool
    created_at: str
    updated_at: str


class SiteListResponse(BaseModel):
    sites: list[SiteOut]


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    database: str
    queue: dict[str, object]
    worker: dict[str, object]


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, object] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorBody
