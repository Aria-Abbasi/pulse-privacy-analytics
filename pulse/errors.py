"""Typed errors shared by the API, ingestion and storage layers."""

from __future__ import annotations

from typing import Any


class PulseError(Exception):
    """Base class for errors that are safe to expose through the HTTP API."""

    code = "internal_error"
    status_code = 500
    default_message = "The request could not be completed."

    def __init__(
        self,
        message: str | None = None,
        *,
        details: dict[str, Any] | None = None,
        code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message or self.default_message)
        self.message = message or self.default_message
        self.details = details or {}
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload


class ConfigError(PulseError):
    code = "configuration_error"
    status_code = 500
    default_message = "The service is misconfigured."


class ValidationError(PulseError):
    code = "invalid_payload"
    status_code = 422
    default_message = "The payload is invalid."


class PayloadTooLarge(ValidationError):
    code = "payload_too_large"
    status_code = 413
    default_message = "The payload exceeds the configured size limit."


class SiteNotFound(PulseError):
    code = "unknown_site"
    status_code = 404
    default_message = "The site key is not registered."


class SiteConflict(PulseError):
    code = "site_conflict"
    status_code = 409
    default_message = "A site with that domain already exists."


class NotFound(PulseError):
    code = "not_found"
    status_code = 404
    default_message = "The requested resource does not exist."


class OriginNotAllowed(PulseError):
    code = "origin_not_allowed"
    status_code = 403
    default_message = "The request origin is not allowed for this site."


class Unauthorized(PulseError):
    code = "unauthorized"
    status_code = 401
    default_message = "A valid admin token is required."


class RateLimited(PulseError):
    code = "rate_limited"
    status_code = 429
    default_message = "Too many events for this site key."


class QueueUnavailable(PulseError):
    code = "queue_unavailable"
    status_code = 503
    default_message = "The ingestion queue is unavailable."


class QueueFull(QueueUnavailable):
    code = "queue_full"
    default_message = "The ingestion queue is full."


class StorageError(PulseError):
    code = "storage_unavailable"
    status_code = 503
    default_message = "The analytics store is unavailable."


class PermanentStorageError(StorageError):
    """A row was rejected by a constraint and can never be stored."""

    code = "storage_rejected"
    status_code = 500
    default_message = "The event was rejected by a storage constraint."
