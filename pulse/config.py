"""Environment-driven configuration.

Every variable read here is documented in `.env.example`. Values are validated once at
startup so a typo fails fast instead of silently disabling a safeguard.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from pulse.errors import ConfigError

DEFAULT_ADMIN_TOKEN = "dev-admin-token"
DEFAULT_HASH_SECRET = "dev-only-hash-secret-please-rotate-0001"
MIN_SECRET_LENGTH = 16
MIN_PRODUCTION_SECRET_LENGTH = 32
MIN_PRODUCTION_TOKEN_LENGTH = 24
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


def _text(env: Mapping[str, str], name: str, default: str) -> str:
    value = env.get(name)
    if value is None:
        return default
    return value.strip()


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(
        f"{name} must be one of true/false, got {raw!r}",
        details={"variable": name},
    )


def _integer(env: Mapping[str, str], name: str, default: int, *, low: int, high: int) -> int:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigError(
            f"{name} must be an integer, got {raw!r}", details={"variable": name}
        ) from exc
    if not low <= value <= high:
        raise ConfigError(
            f"{name} must be between {low} and {high}, got {value}",
            details={"variable": name},
        )
    return value


def _csv(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    raw = env.get(name, "")
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass(frozen=True, slots=True)
class Settings:
    """Immutable runtime configuration."""

    env: str
    host: str
    port: int
    log_level: str
    database_url: str
    redis_url: str
    queue_backend: str
    stream_key: str
    stream_max_len: int
    consumer_group: str
    consumer_name: str
    batch_size: int
    block_ms: int
    claim_idle_ms: int
    max_payload_bytes: int
    rate_limit_per_minute: int
    admin_token: str
    hash_secret: str
    session_timeout_minutes: int
    max_clock_skew_ms: int
    trust_proxy_headers: bool
    cors_origins: tuple[str, ...]
    worker_inline: bool
    filter_bots: bool
    site_cache_ttl_seconds: int

    @property
    def is_production(self) -> bool:
        return self.env.lower() in {"production", "prod"}

    @property
    def session_timeout_ms(self) -> int:
        return self.session_timeout_minutes * 60 * 1000

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ
        settings = cls(
            env=_text(env, "PULSE_ENV", "development").lower() or "development",
            host=_text(env, "PULSE_HOST", "127.0.0.1") or "127.0.0.1",
            port=_integer(env, "PULSE_PORT", 8000, low=1, high=65535),
            log_level=_text(env, "PULSE_LOG_LEVEL", "INFO").upper() or "INFO",
            database_url=_text(env, "PULSE_DATABASE_URL", "sqlite:///./pulse.db")
            or "sqlite:///./pulse.db",
            redis_url=_text(env, "PULSE_REDIS_URL", "redis://127.0.0.1:6379/0"),
            queue_backend=_text(env, "PULSE_QUEUE_BACKEND", "auto").lower() or "auto",
            stream_key=_text(env, "PULSE_STREAM_KEY", "pulse:events") or "pulse:events",
            stream_max_len=_integer(
                env, "PULSE_STREAM_MAX_LEN", 1000000, low=1000, high=100000000
            ),
            consumer_group=_text(env, "PULSE_CONSUMER_GROUP", "pulse-ingest")
            or "pulse-ingest",
            consumer_name=_text(env, "PULSE_CONSUMER_NAME", "worker-1") or "worker-1",
            batch_size=_integer(env, "PULSE_BATCH_SIZE", 200, low=1, high=5000),
            block_ms=_integer(env, "PULSE_BLOCK_MS", 2000, low=0, high=60000),
            claim_idle_ms=_integer(env, "PULSE_CLAIM_IDLE_MS", 60000, low=0, high=3600000),
            max_payload_bytes=_integer(
                env, "PULSE_MAX_PAYLOAD_BYTES", 8192, low=256, high=1048576
            ),
            rate_limit_per_minute=_integer(
                env, "PULSE_RATE_LIMIT_PER_MINUTE", 12000, low=0, high=1000000
            ),
            admin_token=_text(env, "PULSE_ADMIN_TOKEN", DEFAULT_ADMIN_TOKEN),
            hash_secret=_text(env, "PULSE_HASH_SECRET", DEFAULT_HASH_SECRET),
            session_timeout_minutes=_integer(
                env, "PULSE_SESSION_TIMEOUT_MINUTES", 30, low=1, high=120
            ),
            max_clock_skew_ms=_integer(
                env, "PULSE_MAX_CLOCK_SKEW_MS", 86400000, low=0, high=604800000
            ),
            trust_proxy_headers=_flag(env, "PULSE_TRUST_PROXY_HEADERS", False),
            cors_origins=_csv(env, "PULSE_CORS_ORIGINS"),
            worker_inline=_flag(env, "PULSE_WORKER_INLINE", True),
            filter_bots=_flag(env, "PULSE_FILTER_BOTS", True),
            site_cache_ttl_seconds=_integer(
                env, "PULSE_SITE_CACHE_TTL_SECONDS", 30, low=0, high=3600
            ),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.queue_backend not in {"auto", "redis", "memory"}:
            raise ConfigError(
                "PULSE_QUEUE_BACKEND must be auto, redis or memory",
                details={"variable": "PULSE_QUEUE_BACKEND"},
            )
        if len(self.hash_secret) < MIN_SECRET_LENGTH:
            raise ConfigError(
                f"PULSE_HASH_SECRET must be at least {MIN_SECRET_LENGTH} characters",
                details={"variable": "PULSE_HASH_SECRET"},
            )
        if len(self.admin_token) < 8:
            raise ConfigError(
                "PULSE_ADMIN_TOKEN must be at least 8 characters",
                details={"variable": "PULSE_ADMIN_TOKEN"},
            )
        if self.port < 1:
            raise ConfigError("PULSE_PORT must be positive")
        if self.is_production:
            if len(self.hash_secret) < MIN_PRODUCTION_SECRET_LENGTH:
                raise ConfigError(
                    "PULSE_HASH_SECRET must be at least "
                    f"{MIN_PRODUCTION_SECRET_LENGTH} characters in production",
                    details={"variable": "PULSE_HASH_SECRET"},
                )
            if len(self.admin_token) < MIN_PRODUCTION_TOKEN_LENGTH:
                raise ConfigError(
                    "PULSE_ADMIN_TOKEN must be at least "
                    f"{MIN_PRODUCTION_TOKEN_LENGTH} characters in production",
                    details={"variable": "PULSE_ADMIN_TOKEN"},
                )
            if self.hash_secret == DEFAULT_HASH_SECRET:
                raise ConfigError("Refusing to start in production with the default hash secret")
            if self.admin_token == DEFAULT_ADMIN_TOKEN:
                raise ConfigError("Refusing to start in production with the default admin token")

    def describe(self) -> dict[str, object]:
        """Return a log-safe snapshot (never includes secrets)."""
        return {
            "env": self.env,
            "database": self.database_url.split("://", 1)[0],
            "queue": self.queue_backend,
            "redis_configured": bool(self.redis_url),
            "batch_size": self.batch_size,
            "stream_max_len": self.stream_max_len,
            "session_timeout_minutes": self.session_timeout_minutes,
            "worker_inline": self.worker_inline,
            "filter_bots": self.filter_bots,
        }
