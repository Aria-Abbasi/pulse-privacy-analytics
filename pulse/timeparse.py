"""Parsing of dashboard date ranges into half-open epoch-millisecond intervals."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from pulse.errors import ValidationError

MAX_RANGE_DAYS = 366
DEFAULT_RANGE_DAYS = 7


def parse_moment(value: str, *, end_of_day: bool = False) -> int:
    """Parse `YYYY-MM-DD` or an ISO-8601 instant into epoch milliseconds.

    A bare date means 00:00 UTC; with `end_of_day=True` it means the end of that UTC day.
    """
    raw = value.strip()
    if not raw:
        raise ValidationError("Date values must not be empty")
    if len(raw) == 10:
        try:
            day = date.fromisoformat(raw)
        except ValueError as exc:
            raise ValidationError(f"Invalid date: {value!r}") from exc
        moment = datetime(day.year, day.month, day.day, tzinfo=UTC)
        if end_of_day:
            moment += timedelta(days=1)
        return int(moment.timestamp() * 1000)
    candidate = raw.replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValidationError(f"Invalid timestamp: {value!r}") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.astimezone(UTC).timestamp() * 1000)


def resolve_range(
    start: str | None,
    end: str | None,
    *,
    now_ms: int,
    default_days: int = DEFAULT_RANGE_DAYS,
) -> tuple[int, int]:
    """Return a validated half-open [start, end) interval in milliseconds."""
    if start is None and end is None:
        end_ms = now_ms
        start_ms = end_ms - default_days * 86400000
    elif start is None:
        end_ms = parse_moment(end or "", end_of_day=True)
        start_ms = end_ms - default_days * 86400000
    elif end is None:
        start_ms = parse_moment(start)
        end_ms = now_ms
    else:
        start_ms = parse_moment(start)
        end_ms = parse_moment(end, end_of_day=True)
    if start_ms >= end_ms:
        raise ValidationError("start must be before end", details={"start": start, "end": end})
    if end_ms - start_ms > MAX_RANGE_DAYS * 86400000:
        raise ValidationError(f"Ranges may not exceed {MAX_RANGE_DAYS} days")
    if end_ms > now_ms + 86400000:
        raise ValidationError("end must not be more than one day in the future")
    return start_ms, end_ms
