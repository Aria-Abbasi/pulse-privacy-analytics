"""Daily-rotating salted visitor hashing.

The visitor identifier is never stored raw and can never be linked across days:

    salt_d  = HMAC-SHA256(K, site_id || ":" || YYYY-MM-DD)[:16]          (hex, 128 bits)
    visitor = SHA-256(salt_d || 0x1f || day || site_id || client_ip || user_agent
                      || language || viewport_bucket)[:32]               (hex, 128 bits)

K is the server-side secret (PULSE_HASH_SECRET) and never leaves the process. The client
IP is used only as hash input: it is not persisted, not logged, and not returned. Because
salt_d changes at 00:00 UTC, the same device yields an unrelated identifier tomorrow.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime

from pulse.errors import ConfigError

VISITOR_HASH_HEX_LENGTH = 32
SALT_HEX_LENGTH = 32
SEPARATOR = "\x1f"
VIEWPORT_GRID = 200


def utc_day(moment: datetime) -> str:
    """Return the UTC calendar day (YYYY-MM-DD) that owns the timestamp."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%d")


def daily_salt(secret: str, site_id: str, day: str) -> str:
    """Derive the 128-bit per-site, per-day salt from the deployment secret."""
    if not secret:
        raise ConfigError("A hash secret is required to derive visitor identities")
    if not site_id:
        raise ConfigError("A site id is required to derive visitor identities")
    message = f"{site_id}:{day}".encode()
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return digest[:SALT_HEX_LENGTH]


def coarsen_viewport(value: str | None) -> str:
    """Round a "WIDTHxHEIGHT" string down to a coarse grid, e.g. 1440x900 -> 1400x800."""
    if not value:
        return "0x0"
    parts = value.lower().split("x", 1)
    if len(parts) != 2:
        return "0x0"
    try:
        width = int(parts[0])
        height = int(parts[1])
    except ValueError:
        return "0x0"
    if width <= 0 or height <= 0:
        return "0x0"
    return f"{width // VIEWPORT_GRID * VIEWPORT_GRID}x{height // VIEWPORT_GRID * VIEWPORT_GRID}"


def visitor_hash(
    *,
    secret: str,
    site_id: str,
    occurred_at: datetime,
    client_ip: str,
    user_agent: str | None,
    language: str | None = None,
    viewport: str | None = None,
) -> str:
    """Return the 128-bit daily visitor identifier for one request."""
    day = utc_day(occurred_at)
    salt = daily_salt(secret, site_id, day)
    material = SEPARATOR.join(
        [
            salt,
            day,
            site_id,
            client_ip or "",
            (user_agent or "").strip(),
            (language or "").strip().lower()[:16],
            coarsen_viewport(viewport),
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:VISITOR_HASH_HEX_LENGTH]


def constant_time_equal(left: str, right: str) -> bool:
    """Compare two secrets without leaking length or prefix information."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
