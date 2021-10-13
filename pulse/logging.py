"""Structured JSON logging with request correlation and secret redaction."""

from __future__ import annotations

import contextvars
import logging
import re
from datetime import UTC, datetime
from typing import Any

try:
    import orjson

    def _dumps(payload: dict[str, Any]) -> str:
        return orjson.dumps(payload, option=orjson.OPT_UTC_Z).decode("utf-8")

except ImportError:  # pragma: no cover - orjson is a declared dependency
    import json

    def _dumps(payload: dict[str, Any]) -> str:
        return json.dumps(payload, default=str, separators=(",", ":"))


request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "pulse_request_id", default=None
)
site_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "pulse_site_id", default=None
)

_REDACT_KEYS = frozenset(
    {
        "token",
        "admin_token",
        "secret",
        "hash_secret",
        "authorization",
        "password",
        "cookie",
        "set-cookie",
        "api_key",
    }
)
_SECRET_PATTERN = re.compile(r"(pk_[a-f0-9]{8,})")
_REDACTED = "[redacted]"


def redact(value: Any) -> Any:
    """Recursively remove secrets from a log payload."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if str(key).lower() in _REDACT_KEYS:
                cleaned[key] = _REDACTED
            else:
                cleaned[key] = redact(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _SECRET_PATTERN.sub(_REDACTED, value)
    return value


class JsonFormatter(logging.Formatter):
    """Emit one JSON object per line with correlation ids attached."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = request_id_var.get()
        if request_id:
            payload["request_id"] = request_id
        site_id = site_id_var.get()
        if site_id:
            payload["site_id"] = site_id
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(redact(fields))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        try:
            return _dumps(payload)
        except (TypeError, ValueError):
            payload["fields_repr"] = repr(fields)
            return _dumps(payload)


def configure_logging(level: str = "INFO") -> None:
    """Install the JSON handler on the root logger exactly once."""
    root = logging.getLogger()
    numeric = getattr(logging, level.upper(), logging.INFO)
    root.setLevel(numeric)
    for handler in list(root.handlers):
        if getattr(handler, "_pulse_handler", False):
            handler.setLevel(numeric)
            return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    handler.setLevel(numeric)
    handler._pulse_handler = True  # type: ignore[attr-defined]
    root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
