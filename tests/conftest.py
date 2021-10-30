"""Pytest fixtures: isolated SQLite database, in-memory queue, HTTP client."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio

from pulse.api.app import create_app
from pulse.config import Settings
from pulse.service import PulseService

TEST_ENV: dict[str, str] = {
    "PULSE_ENV": "test",
    "PULSE_LOG_LEVEL": "WARNING",
    "PULSE_QUEUE_BACKEND": "memory",
    "PULSE_CONSUMER_NAME": "test-consumer",
    "PULSE_BATCH_SIZE": "50",
    "PULSE_BLOCK_MS": "0",
    "PULSE_CLAIM_IDLE_MS": "0",
    "PULSE_ADMIN_TOKEN": "test-admin-token",
    "PULSE_HASH_SECRET": "test-hash-secret-0123456789abcdef",
    "PULSE_RATE_LIMIT_PER_MINUTE": "1000",
    "PULSE_WORKER_INLINE": "false",
    "PULSE_SITE_CACHE_TTL_SECONDS": "0",
    "PULSE_TRUST_PROXY_HEADERS": "false",
}


@pytest.fixture
def settings(tmp_path) -> Settings:
    env = dict(TEST_ENV)
    env["PULSE_DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path / 'pulse-test.db'}"
    return Settings.from_env(env)


@pytest_asyncio.fixture
async def service(settings: Settings) -> AsyncIterator[PulseService]:
    pulse = PulseService(settings)
    await pulse.start()
    try:
        yield pulse
    finally:
        await pulse.stop()


@pytest_asyncio.fixture
async def client(service: PulseService, settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    application = create_app(settings, service=service)
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://pulse.test",
        headers={"x-admin-token": settings.admin_token},
    ) as http_client:
        yield http_client
