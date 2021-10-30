"""Configuration parsing and production guardrails."""

from __future__ import annotations

import pytest

from pulse.config import DEFAULT_ADMIN_TOKEN, DEFAULT_HASH_SECRET, Settings
from pulse.errors import ConfigError

BASE = {
    "PULSE_ENV": "development",
    "PULSE_ADMIN_TOKEN": "unit-test-admin-token",
    "PULSE_HASH_SECRET": "unit-test-hash-secret-0123456789",
}


def test_defaults_are_applied() -> None:
    settings = Settings.from_env({})
    assert settings.env == "development"
    assert settings.port == 8000
    assert settings.queue_backend == "auto"
    assert settings.session_timeout_ms == 1_800_000
    assert settings.max_payload_bytes == 8192
    assert settings.worker_inline is True


def test_overrides_are_parsed() -> None:
    settings = Settings.from_env(
        {
            **BASE,
            "PULSE_PORT": "9001",
            "PULSE_BATCH_SIZE": "25",
            "PULSE_TRUST_PROXY_HEADERS": "yes",
            "PULSE_CORS_ORIGINS": "https://a.example, https://b.example",
            "PULSE_SESSION_TIMEOUT_MINUTES": "45",
        }
    )
    assert settings.port == 9001
    assert settings.batch_size == 25
    assert settings.trust_proxy_headers is True
    assert settings.cors_origins == ("https://a.example", "https://b.example")
    assert settings.session_timeout_ms == 45 * 60 * 1000


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PULSE_PORT", "not-a-number"),
        ("PULSE_PORT", "0"),
        ("PULSE_BATCH_SIZE", "0"),
        ("PULSE_MAX_PAYLOAD_BYTES", "10"),
        ("PULSE_TRUST_PROXY_HEADERS", "sometimes"),
        ("PULSE_QUEUE_BACKEND", "carrier-pigeon"),
    ],
)
def test_invalid_values_are_rejected(name: str, value: str) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({**BASE, name: value})


def test_short_secret_is_rejected() -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({**BASE, "PULSE_HASH_SECRET": "short"})


def test_production_requires_rotated_secrets() -> None:
    with pytest.raises(ConfigError):
        Settings.from_env(
            {"PULSE_ENV": "production", "PULSE_ADMIN_TOKEN": DEFAULT_ADMIN_TOKEN,
             "PULSE_HASH_SECRET": DEFAULT_HASH_SECRET}
        )
    with pytest.raises(ConfigError):
        Settings.from_env(
            {
                "PULSE_ENV": "production",
                "PULSE_ADMIN_TOKEN": "x" * 40,
                "PULSE_HASH_SECRET": "short-secret",
            }
        )
    settings = Settings.from_env(
        {
            "PULSE_ENV": "production",
            "PULSE_ADMIN_TOKEN": "a" * 32,
            "PULSE_HASH_SECRET": "b" * 40,
        }
    )
    assert settings.is_production is True


def test_describe_never_leaks_secrets() -> None:
    settings = Settings.from_env({**BASE, "PULSE_REDIS_URL": "redis://cache:6379/0"})
    described = repr(settings.describe())
    assert settings.admin_token not in described
    assert settings.hash_secret not in described
    assert "redis://cache" not in described
    assert described.count("redis_configured") == 1
