"""HTTP contract tests: beacon ingestion, auth, site CRUD, stats and failures."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from pulse.analytics.queries import Analytics
from pulse.api.app import create_app
from pulse.config import Settings
from pulse.ingestion.collector import TokenBucket
from pulse.service import PulseService
from pulse.storage import utc_now_ms
from tests.helpers import make_event, seed

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36"
)


def iso(timestamp_ms: int) -> str:
    return (
        datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC)
        .isoformat()
        .replace("+00:00", "Z")
    )


async def create_site(
    client: httpx.AsyncClient,
    *,
    name: str = "Docs",
    domain: str = "docs.example.com",
    origins: list[str] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name, "domain": domain}
    if origins is not None:
        body["allowed_origins"] = origins
    response = await client.post("/api/sites", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def event_body(key: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "site": key,
        "kind": "pageview",
        "path": "/",
        "title": "Home",
        "viewport": "1440x900",
        "lang": "en-US",
    }
    body.update(overrides)
    return body


async def test_health_reports_components(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["queue"]["backend"] == "memory"
    assert body["worker"]["consumer"] == "test-consumer"
    assert body["version"]


async def test_root_describes_the_service(client: httpx.AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 200
    assert response.json()["docs"] == "/docs"


async def test_admin_endpoints_require_the_token(
    service: PulseService, settings: Settings
) -> None:
    application = create_app(settings, service=service)
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://pulse.test") as anon:
        unauthorized = await anon.get("/api/sites")
        assert unauthorized.status_code == 401
        assert unauthorized.json()["error"]["code"] == "unauthorized"
        wrong = await anon.get("/api/sites", headers={"x-admin-token": "wrong-token"})
        assert wrong.status_code == 401
        bearer = await anon.get(
            "/api/sites", headers={"authorization": f"Bearer {settings.admin_token}"}
        )
        assert bearer.status_code == 200
        assert (await anon.get("/api/health")).status_code == 200


async def test_site_lifecycle(client: httpx.AsyncClient) -> None:
    site = await create_site(client)
    assert site["public_key"].startswith("pk_")
    assert site["archived"] is False
    listed = (await client.get("/api/sites")).json()["sites"]
    assert [item["id"] for item in listed] == [site["id"]]

    patched = await client.patch(f"/api/sites/{site['id']}", json={"name": "Renamed"})
    assert patched.status_code == 200
    assert patched.json()["name"] == "Renamed"

    rotated = await client.post(f"/api/sites/{site['id']}/rotate-key")
    assert rotated.status_code == 200
    assert rotated.json()["public_key"] != site["public_key"]

    duplicate = await client.post(
        "/api/sites", json={"name": "Other", "domain": "docs.example.com"}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "site_conflict"

    deleted = await client.delete(f"/api/sites/{site['id']}")
    assert deleted.status_code == 204
    assert (await client.get("/api/sites")).json()["sites"] == []
    assert (await client.get(f"/api/sites/{site['id']}")).status_code == 404


async def test_patch_rejects_a_duplicate_domain(client: httpx.AsyncClient) -> None:
    await create_site(client, domain="one.example.com")
    second = await create_site(client, name="Two", domain="two.example.com")
    response = await client.patch(
        f"/api/sites/{second['id']}", json={"domain": "one.example.com"}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "site_conflict"
    unchanged = await client.get(f"/api/sites/{second['id']}")
    assert unchanged.json()["domain"] == "two.example.com"


async def test_archived_sites_stop_accepting_events(client: httpx.AsyncClient) -> None:
    site = await create_site(client, domain="archive.example.com")
    patched = await client.patch(f"/api/sites/{site['id']}", json={"archived": True})
    assert patched.json()["archived"] is True
    assert (await client.get("/api/sites")).json()["sites"] == []
    response = await client.post(
        "/collect",
        json=event_body(site["public_key"]),
        headers={"user-agent": BROWSER_UA},
    )
    assert response.status_code == 404


async def test_collect_flushes_into_analytics(
    client: httpx.AsyncClient, service: PulseService
) -> None:
    site = await create_site(client)
    for path in ("/", "/", "/pricing"):
        response = await client.post(
            "/collect",
            json=event_body(site["public_key"], path=path),
            headers={"user-agent": BROWSER_UA},
        )
        assert response.status_code == 202
        assert response.headers["x-event-id"].startswith(site["id"])
    await service.drain()
    assert await service.database.count_events(site["id"]) == 3

    summary = (await client.get(f"/api/sites/{site['id']}/summary")).json()
    assert summary["pageviews"] == 3
    assert summary["visitors"] == 1
    assert summary["sessions"] == 1
    assert summary["bounce_rate"] == 0.0

    pages = (await client.get(f"/api/sites/{site['id']}/top/pages")).json()
    assert [row["key"] for row in pages["rows"]] == ["/", "/pricing"]
    assert pages["rows"][0]["views"] == 2

    series = (
        await client.get(
            f"/api/sites/{site['id']}/timeseries", params={"interval": "day"}
        )
    ).json()
    assert sum(bucket["pageviews"] for bucket in series["buckets"]) == 3


async def test_raw_ip_is_never_persisted(
    client: httpx.AsyncClient, service: PulseService
) -> None:
    site = await create_site(client, domain="privacy.example.com")
    response = await client.post(
        "/collect",
        json=event_body(site["public_key"]),
        headers={"user-agent": BROWSER_UA, "x-forwarded-for": "203.0.113.9"},
    )
    assert response.status_code == 202
    await service.drain()
    async with service.database.engine.connect() as conn:
        row = (await conn.execute(text("SELECT * FROM events"))).mappings().first()
    assert row is not None
    dumped = json.dumps(dict(row), default=str)
    assert "203.0.113.9" not in dumped
    assert "127.0.0.1" not in dumped
    assert len(row["visitor_hash"]) == 32


async def test_text_plain_beacons_are_accepted(
    client: httpx.AsyncClient, service: PulseService
) -> None:
    site = await create_site(client, domain="beacon.example.com")
    response = await client.post(
        "/collect",
        content=json.dumps(event_body(site["public_key"], path="/beacon")),
        headers={"content-type": "text/plain;charset=UTF-8", "user-agent": BROWSER_UA},
    )
    assert response.status_code == 202
    await service.drain()
    assert await service.database.count_events(site["id"]) == 1


async def test_duplicate_event_ids_are_idempotent(
    client: httpx.AsyncClient, service: PulseService
) -> None:
    site = await create_site(client, domain="dup.example.com")
    body = event_body(site["public_key"], event_id="duplicate-event-1")
    first = await client.post("/collect", json=body, headers={"user-agent": BROWSER_UA})
    second = await client.post("/collect", json=body, headers={"user-agent": BROWSER_UA})
    assert first.status_code == 202
    assert second.status_code == 202
    await service.drain()
    assert await service.database.count_events(site["id"]) == 1


async def test_collect_rejects_unknown_site(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/collect",
        json=event_body("pk_" + "e" * 24),
        headers={"user-agent": BROWSER_UA},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_site"


@pytest.mark.parametrize(
    ("body", "expected_code"),
    [
        ({"site": None, "kind": "pageview", "path": "/", "ts": -5}, 422),
        ({"site": None, "kind": "event", "path": "/"}, 422),
        ({"site": None, "kind": "pageview", "path": "relative"}, 422),
        ({"site": None, "kind": "pageview", "path": "/", "referrer": "javascript:1"}, 422),
        ({"site": None, "kind": "pageview", "path": "/", "props": {"Bad": 1}}, 422),
    ],
)
async def test_collect_rejects_invalid_fields(
    client: httpx.AsyncClient,
    body: dict[str, Any],
    expected_code: int,
) -> None:
    site = await create_site(client, domain="reject.example.com")
    payload = {**body, "site": site["public_key"]}
    response = await client.post(
        "/collect", json=payload, headers={"user-agent": BROWSER_UA}
    )
    assert response.status_code == expected_code, response.text
    assert response.json()["error"]["code"] == "invalid_payload"
    assert response.json()["error"]["details"]["errors"]


async def test_collect_rejects_malformed_json(client: httpx.AsyncClient) -> None:
    await create_site(client, domain="malformed.example.com")
    response = await client.post(
        "/collect",
        content=b"{not json",
        headers={"content-type": "application/json", "user-agent": BROWSER_UA},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_payload"


async def test_empty_and_oversized_bodies_are_rejected(
    client: httpx.AsyncClient,
) -> None:
    site = await create_site(client, domain="sizes.example.com")
    empty = await client.post(
        "/collect", content=b"", headers={"user-agent": BROWSER_UA}
    )
    assert empty.status_code == 422
    oversized_body = json.dumps({"site": site["public_key"], "padding": "x" * 9000})
    oversized = await client.post(
        "/collect",
        content=oversized_body,
        headers={"content-type": "application/json", "user-agent": BROWSER_UA},
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "payload_too_large"


async def test_bots_are_dropped_without_persisting(
    client: httpx.AsyncClient, service: PulseService
) -> None:
    site = await create_site(client, domain="bots.example.com")
    response = await client.post(
        "/collect",
        json=event_body(site["public_key"]),
        headers={"user-agent": "Mozilla/5.0 (compatible; Googlebot/2.1)"},
    )
    assert response.status_code == 204
    await service.drain()
    assert await service.database.count_events(site["id"]) == 0


async def test_rate_limit_returns_429(
    client: httpx.AsyncClient, service: PulseService
) -> None:
    site = await create_site(client, domain="limited.example.com")
    assert service.collector is not None
    service.collector.rate_limiter = TokenBucket(1)
    first = await client.post(
        "/collect", json=event_body(site["public_key"]), headers={"user-agent": BROWSER_UA}
    )
    second = await client.post(
        "/collect", json=event_body(site["public_key"]), headers={"user-agent": BROWSER_UA}
    )
    assert first.status_code == 202
    assert second.status_code == 429
    assert second.headers["retry-after"] == "5"
    assert second.json()["error"]["code"] == "rate_limited"


async def test_allowed_origins_are_enforced(client: httpx.AsyncClient) -> None:
    site = await create_site(
        client,
        domain="secure.example.com",
        origins=["https://secure.example.com"],
    )
    denied = await client.post(
        "/collect",
        json=event_body(site["public_key"]),
        headers={"user-agent": BROWSER_UA, "origin": "https://evil.example"},
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "origin_not_allowed"
    allowed = await client.post(
        "/collect",
        json=event_body(site["public_key"]),
        headers={"user-agent": BROWSER_UA, "origin": "https://secure.example.com"},
    )
    assert allowed.status_code == 202
    same_origin = await client.post(
        "/collect",
        json=event_body(site["public_key"]),
        headers={"user-agent": BROWSER_UA},
    )
    assert same_origin.status_code == 202


async def test_collect_preflight_is_answered(client: httpx.AsyncClient) -> None:
    response = await client.options(
        "/collect",
        headers={
            "origin": "https://dashboard.example",
            "access-control-request-method": "POST",
        },
    )
    assert response.status_code == 204
    assert response.headers["access-control-allow-origin"] == "https://dashboard.example"
    assert "POST" in response.headers["access-control-allow-methods"]


async def test_funnel_endpoint_uses_seeded_events(
    client: httpx.AsyncClient, service: PulseService
) -> None:
    site = await create_site(client, domain="funnel-api.example.com")
    now = utc_now_ms()
    rows = [
        make_event(
            site["id"], visitor="a" * 32, occurred_at_ms=now - 7_200_000, path="/"
        ),
        make_event(
            site["id"],
            visitor="a" * 32,
            occurred_at_ms=now - 7_100_000,
            kind="event",
            name="signup",
        ),
        make_event(
            site["id"],
            visitor="b" * 32,
            occurred_at_ms=now - 7_200_000,
            path="/",
        ),
    ]
    await seed(service, rows)
    payload = {
        "steps": [
            {"kind": "pageview", "value": "/"},
            {"kind": "event", "value": "signup"},
        ],
        "window_minutes": 60,
    }
    params = {"start": iso(now - 86_400_000), "end": iso(now + 60_000)}
    response = await client.post(
        f"/api/sites/{site['id']}/funnel", json=payload, params=params
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entry_visitors"] == 2
    assert body["converted_visitors"] == 1
    assert body["conversion_rate"] == 0.5
    assert body["steps"][1]["dropped"] == 1


async def test_stats_validate_site_and_parameters(
    client: httpx.AsyncClient,
) -> None:
    site = await create_site(client, domain="params.example.com")
    assert (
        await client.get(f"/api/sites/{site['id']}/timeseries", params={"interval": "year"})
    ).status_code == 422
    assert (
        await client.get(f"/api/sites/{site['id']}/top/pages", params={"limit": 0})
    ).status_code == 422
    assert (await client.get("/api/sites/site_missing/summary")).status_code == 404
    assert (
        await client.get(
            f"/api/sites/{site['id']}/summary",
            params={"start": "2021-10-10", "end": "2021-10-01"},
        )
    ).status_code == 422
    bad_funnel = await client.post(
        f"/api/sites/{site['id']}/funnel",
        json={"steps": [{"kind": "pageview", "value": "/"}]},
    )
    assert bad_funnel.status_code == 422


async def test_unknown_stats_dimension_is_rejected(client: httpx.AsyncClient) -> None:
    site = await create_site(client, domain="dimension.example.com")
    response = await client.get(f"/api/sites/{site['id']}/top/unknown")
    assert response.status_code == 422


async def test_analytics_are_typed(service: PulseService) -> None:
    site = await service.database.create_site(name="Typed", domain="typed.example.com")
    analytics = Analytics(service.database)
    summary = await analytics.summary(site["id"], utc_now_ms() - 86400000, utc_now_ms())
    assert summary["pageviews"] == 0
    assert summary["bounce_rate"] == 0.0
    assert summary["sessions"] == 0
