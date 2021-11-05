# Pulse — cookieless, privacy-first web analytics

Pulse is a self-hosted analytics pipeline for people who want product-grade traffic numbers
without cookies, browser identifiers, or a third-party script phoning home. A **1.9 KB**
vanilla-JS tracker sends pageviews and custom events through `navigator.sendBeacon`; a
FastAPI service validates and hashes them, pushes them to **Redis Streams**, and a batch
consumer flushes them into **PostgreSQL** (or SQLite for local work) where time-bucketed SQL
answers the questions dashboards actually ask: uniques, bounce rate, session duration, top
pages, referrers, and multi-step conversion funnels.

The dashboard is a Next.js App Router application that talks to the API through a server-side
proxy, so the admin token never reaches the browser.

---

## The problem

Cookie banners are a symptom, not a strategy. Most "privacy-friendly" analytics tools still
ship a persistent identifier, still store raw IP addresses in a log somewhere, and still make
it impossible to explain what a row in the database means. Pulse takes the opposite approach:

* **No cookies, no localStorage, no fingerprint persistence.** The tracker writes nothing to
  the device.
* **No raw IP storage.** The IP is used once, as an input to a keyed hash, and discarded.
* **Daily rotation.** The visitor hash changes at 00:00 UTC, so yesterday's identifier cannot
  be joined to today's.
* **Explainable SQL.** Every number in the dashboard maps to a query in
  `pulse/analytics/sql.py`.
* **Boring operations.** One Redis Stream, one consumer group, one transactional flush, a
  pending list that survives crashes, and an idempotent insert that makes redelivery safe.

## Architecture

```mermaid
flowchart LR
  T["Tracker pulse.min.js"] -->|"sendBeacon POST /collect"| C["FastAPI collector"]
  C -->|"validate + hash"| Q[("Redis Stream pulse:events")]
  Q -->|"XREADGROUP batch"| W["Batch consumer"]
  W -->|"transaction + ON CONFLICT"| P[("PostgreSQL / SQLite")]
  W -->|"XACK"| Q
  W -.->|"XAUTOCLAIM pending"| Q
  D["Next.js dashboard"] -->|"/api/pulse proxy"| A["FastAPI admin + stats API"]
  A -->|"time-bucketed SQL"| P
```

Request path for a beacon:

1. `POST /collect` reads at most `PULSE_MAX_PAYLOAD_BYTES` (8 KiB by default), parses the
   JSON body itself because `sendBeacon` sends `text/plain`, and validates it with Pydantic.
2. Bots are filtered by user-agent family, the site key is resolved through a short TTL
   cache, and a per-site token bucket bounds flooding.
3. The visitor hash is computed (see below) and the normalized row is `XADD`-ed to the stream.
4. The consumer reads up to `PULSE_BATCH_SIZE` messages with `XREADGROUP`, inserts the batch
   in one transaction, rebuilds the affected daily rollups from the events table, and only then
   `XACK`s. A crash between insert and ack leaves messages pending; they are reclaimed with
   `XAUTOCLAIM` after `PULSE_CLAIM_IDLE_MS`.
5. Duplicate delivery is harmless: `events.id` is the primary key and the insert uses
   `ON CONFLICT (id) DO NOTHING`.
6. A batch rejected by a constraint (for example an event whose site was deleted while it
   waited in the stream) is retried row by row. Rows that can never be stored are
   acknowledged as dead letters, counted, and logged, so one poisoned event cannot wedge the
   pending list or block its healthy neighbours.

## The privacy model

### Daily-salted visitor hash

For a site `s`, UTC day `d`, deployment secret `K`, client IP `ip`, user agent `ua`,
language `lang` and screen bucket `vp`:

```text
salt_d  = HMAC-SHA256(K, s || ":" || d)            truncated to 16 bytes -> 32 hex chars
signals = d || 0x1f || s || 0x1f || ip || 0x1f || ua || 0x1f || lang || 0x1f || vp
visitor = SHA-256(salt_d || 0x1f || signals)       truncated to 16 bytes -> 32 hex chars
```

Properties that the test suite pins down:

| Property | Test |
| --- | --- |
| Same visitor, same day, same site → identical hash | `tests/test_hashing.py` |
| Same visitor, next UTC day → unrelated hash | `tests/test_hashing.py` |
| Different site or coarse signal → different hash | `tests/test_hashing.py` |
| Raw IP never appears in a stored row | `tests/test_api.py` |

`vp` is a 200-pixel bucket (`1440x900` → `1400x800`), which keeps the signal coarse. The hash
is truncated to 128 bits: collisions are irrelevant at analytics scale and the truncation
removes any temptation to use it as a stable user id.

### What is stored

An event row contains only: site, kind, path, event name, referrer **host**, three UTM tags,
visitor hash, coarse browser/OS family, viewport bucket, language, timestamps, and validated
custom properties. No IP, no user agent, no full referrer URL, no cookies.

## Analytics engine

All timestamps are stored as **epoch milliseconds** in a `BIGINT`, so PostgreSQL and SQLite
evaluate the same SQL identically.

**Time buckets** (hour, day, week):

```sql
bucket = (occurred_at_ms / 1000 / :seconds) * :seconds
```

**Sessions** use the standard 30-minute inactivity rule. A window function marks a new session
whenever the gap to the previous pageview exceeds the timeout:

```sql
CASE WHEN occurred_at_ms - LAG(occurred_at_ms) OVER (
         PARTITION BY visitor_hash ORDER BY occurred_at_ms
     ) > 1800000 THEN 1 ELSE 0 END
```

A running `SUM` of that marker numbers the sessions. A session with exactly one pageview is a
**bounce**; bounce rate is `bounces / sessions`. Average duration is
`Σ(ended_at − started_at) / sessions`; the median uses `ROW_NUMBER()` over the ordered
durations so it works on both databases without a percentile extension.

**Funnels** are sequential and windowed. Step 0 defines the cohort and its entry timestamp
`t0`; step *k* must satisfy `t_k > t_(k−1)` and `t_k ≤ t0 + window`. The query is generated as
one CTE per step, which makes the drop-off math auditable:

```text
step_conversion(k) = visitors(k) / visitors(k−1)
conversion_from_entry = visitors(k) / visitors(0)
dropoff(k) = 1 − step_conversion(k)
```

## Quickstart

### 1. Backend

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env            # edit secrets if you plan to expose it

pulse site-create --name "Docs" --domain docs.example.com
# id:         site_...
# public key: pk_...
pulse serve                     # http://127.0.0.1:8000/docs
```

SQLite is the default database and the in-process queue is the automatic fallback when Redis
is not running, so the above works with no infrastructure.

### 2. Dashboard

```bash
cd web
npm install
printf 'PULSE_API_URL=http://127.0.0.1:8000\nPULSE_ADMIN_TOKEN=dev-admin-token\n' > .env.local
npm run dev                     # http://127.0.0.1:3000
```

The dashboard proxies every API call through `/api/pulse/*` using the server-only
`PULSE_ADMIN_TOKEN`, so the token is never bundled into client JavaScript.

### 3. Tracker

The build step writes the minified artifact and refuses to ship anything at or above 2048 bytes:

```bash
python -m pulse.tracker_build   # web/public/pulse.min.js (1885 bytes)
```

Add the snippet to your site:

```html
<script defer src="/pulse.min.js"
        data-site="pk_your_public_key"
        data-endpoint="http://127.0.0.1:8000/collect"></script>
```

Custom events are one call:

```js
window.pulse("signup", { plan: "pro", seats: 3 });
```

### Docker Compose

```bash
export PULSE_ADMIN_TOKEN=$(openssl rand -hex 24)
export PULSE_HASH_SECRET=$(openssl rand -hex 32)
docker compose up --build
```

That brings up PostgreSQL 16.4, Redis 7.4.1, the API on `:8000` and the dashboard on `:3000`,
each with a healthcheck. Compose refuses to start without real secrets because the API refuses
to boot in production with defaults.

## Environment variables

Every variable the code reads is listed in `.env.example`; the table below is the same contract.

| Variable | Default | Purpose |
| --- | --- | --- |
| `PULSE_ENV` | `development` | Enables production secret guardrails when set to `production`. |
| `PULSE_HOST` | `127.0.0.1` | Bind address for `pulse serve`. |
| `PULSE_PORT` | `8000` | Bind port for `pulse serve`. |
| `PULSE_LOG_LEVEL` | `INFO` | Root log level; output is one JSON object per line. |
| `PULSE_DATABASE_URL` | `sqlite:///./pulse.db` | SQLAlchemy URL. `postgres://` and `sqlite+aiosqlite://` aliases are normalized. |
| `PULSE_REDIS_URL` | `redis://127.0.0.1:6379/0` | Stream backend. |
| `PULSE_QUEUE_BACKEND` | `auto` | `auto`, `redis`, or `memory`. `auto` falls back to memory outside production. |
| `PULSE_STREAM_KEY` | `pulse:events` | Redis stream name. |
| `PULSE_STREAM_MAX_LEN` | `1000000` | Approximate `MAXLEN` trim on `XADD`. |
| `PULSE_CONSUMER_GROUP` | `pulse-ingest` | Consumer group created with `XGROUP CREATE`. |
| `PULSE_CONSUMER_NAME` | `worker-1` | Consumer name inside the group. |
| `PULSE_BATCH_SIZE` | `200` | Messages per `XREADGROUP` and per transaction. |
| `PULSE_BLOCK_MS` | `2000` | `XREADGROUP` block time. |
| `PULSE_CLAIM_IDLE_MS` | `60000` | Idle threshold before `XAUTOCLAIM` reclaims a pending message. |
| `PULSE_MAX_PAYLOAD_BYTES` | `8192` | Hard limit for a `/collect` body. |
| `PULSE_RATE_LIMIT_PER_MINUTE` | `12000` | Per-site token bucket capacity; `0` disables limiting. |
| `PULSE_ADMIN_TOKEN` | `dev-admin-token` | Required by every admin endpoint; must be ≥ 24 chars in production. |
| `PULSE_HASH_SECRET` | dev value | HMAC key for the daily salt; must be ≥ 32 chars in production. |
| `PULSE_SESSION_TIMEOUT_MINUTES` | `30` | Inactivity gap that starts a new session. |
| `PULSE_MAX_CLOCK_SKEW_MS` | `86400000` | Client timestamps outside this window are replaced by the server clock. |
| `PULSE_TRUST_PROXY_HEADERS` | `false` | Trust `X-Forwarded-For`; enable only behind a proxy that overwrites it. |
| `PULSE_CORS_ORIGINS` | empty | Extra origins allowed to call the admin API from a browser. |
| `PULSE_WORKER_INLINE` | `true` | Run the consumer inside the API process. |
| `PULSE_FILTER_BOTS` | `true` | Drop crawler user agents. |
| `PULSE_SITE_CACHE_TTL_SECONDS` | `30` | Site-key cache TTL in the collector. |
| `PULSE_API_URL` | `http://127.0.0.1:8000` | Dashboard proxy target (server-side only). |
| `NEXT_PUBLIC_PULSE_API_URL` | `http://127.0.0.1:8000` | Public API base used to render the tracker snippet. |

## API

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `POST` | `/collect` | site key in body | Ingest one pageview or custom event. |
| `GET` | `/api/health` | none | Database, queue and consumer status. |
| `GET` | `/api/sites` | admin token | List active sites. |
| `POST` | `/api/sites` | admin token | Register a site and mint a public key. |
| `GET` | `/api/sites/{id}` | admin token | Read one site. |
| `PATCH` | `/api/sites/{id}` | admin token | Rename, re-domain, set origins, archive. |
| `POST` | `/api/sites/{id}/rotate-key` | admin token | Mint a new public key immediately. |
| `DELETE` | `/api/sites/{id}` | admin token | Delete a site and all of its events. |
| `GET` | `/api/sites/{id}/summary` | admin token | Visitors, pageviews, sessions, bounce, durations. |
| `GET` | `/api/sites/{id}/timeseries` | admin token | Zero-filled buckets; `interval` is hour, day or week. |
| `GET` | `/api/sites/{id}/top/{dimension}` | admin token | Ranked rows with share; dimension is pages, referrers, events or browsers. |
| `POST` | `/api/sites/{id}/funnel` | admin token | Sequential funnel with drop-off. |

Admin requests use `X-Admin-Token: <token>` (a `Bearer` header also works). Errors are
structured as `{"error": {"code": "...", "message": "...", "details": {...}}}`; validation
errors never echo the submitted payload back.

## Tracker

`tracker/pulse.js` is the readable source; `pulse/tracker_build.py` is a deterministic
comment-stripping minifier that writes `web/public/pulse.min.js` and enforces the size budget.
The test suite rebuilds the artifact and asserts it is byte-identical, so the committed file can
never drift from the source.

It captures: page path, referrer, document title, the five `utm_*` tags, a 200 px viewport
bucket, and language. The API validates the title for abuse but does not persist it: the events
table stores only the path, the referrer host, the UTM tags and coarse device fields. It sends via `sendBeacon` with a `fetch(keepalive)` fallback, hooks
`history.pushState`/ `popstate` for client-side routing, and exposes `window.pulse(name, props)`.
It does not read or write cookies, `localStorage`, `sessionStorage`, or `indexedDB`.

## Testing

```bash
# Python: 120 tests, unit + integration, in-memory queue and fakeredis parity
python -m pytest -q

# TypeScript: typecheck, component tests, production build
cd web
npx tsc --noEmit
npx vitest run
npm run build

# Or everything through the Makefile
make test PYTHON=/path/to/venv/bin/python
make lint
```

The Python suite covers the daily salt, validation, bot filtering, rate limiting, Redis and
memory queue parity, ack/pending reclaim, idempotent redelivery, transactional flush failure,
poison-row dead-lettering, credential redaction, sessionization boundaries, funnel accuracy,
API auth, payload limits and the tracker size budget. The Vitest suite covers formatting, date presets, funnel math, the API client, and the
sparkline/funnel components.

Docker is never required to run the tests.

## Security and trade-offs

**Threat model.** The public site key is embedded in HTML and is therefore public. It is not a
secret and cannot be: the protections that matter are input validation, payload limits, bot
filtering, per-site rate limiting, and an optional origin lock per site. The origin lock rejects
any request whose `Origin` header is present but not on the allow list; a missing header is
accepted because same-origin beacons do not always send one, so the lock is abuse hygiene
rather than authentication. The admin token is a
server-side secret; the dashboard holds it in the Next.js process and never in the browser.

**Constant-time comparison.** Admin tokens are compared with `hmac.compare_digest`, so a
timing side channel cannot be used to recover a prefix.

**Log hygiene.** Structured logs redact keys named `token`, `secret`, `authorization`,
`password`, `cookie`, and scrub public keys. Redis DSNs lose their userinfo before they reach
a log line or an exception, so a password in `PULSE_REDIS_URL` cannot leak through a startup
traceback. Neither IPs nor user agents are logged.

**Dashboard exposure.** The Next.js proxy is intentionally unauthenticated — it is the
self-hosted operator's job to put the dashboard behind an access gate (VPN, reverse-proxy
auth, or an identity-aware proxy). The proxy holds the admin token server-side; public
exposure of port 3000 without such a gate would expose the admin API.

**Idempotency over exactly-once.** Redis Streams give at-least-once delivery. Pulse embraces
that: the events primary key makes writes idempotent, and daily rollups are recomputed from the
events table inside the same transaction instead of being incremented blindly.

| Decision | Cost | Benefit |
| --- | --- | --- |
| 30-minute session gap | Short visits can split | Matches the industry-standard definition |
| Daily salt rotation | No multi-day funnels across UTC days | Yesterday's hash cannot be joined to today's |
| 128-bit truncated hash | Rare collisions at very large scale | No stable cross-site identifier exists |
| Server-side proxy for the dashboard | One extra hop per request | Admin token never reaches the browser |
| Single-threaded storage gateway | Serialized writes | SQLite thread affinity is respected and transactions stay simple |
| Referrer host only | No full referral paths | Full URLs frequently carry personal data |

**Performance.** `/collect` does one cache lookup, one hash and one `XADD`; no database write
happens on the request path. The consumer batches up to 200 rows per transaction. Indexes on
`(site_id, occurred_at_ms)`, `(site_id, visitor_hash, occurred_at_ms)` and
`(site_id, name, occurred_at_ms)` keep the dashboard queries fast. Hourly buckets are capped at
5000 points per request so a wide range cannot exhaust memory.

## Repository layout

```text
pulse-privacy-analytics/
├── tracker/pulse.js              readable tracker source
├── pulse/
│   ├── api/app.py                FastAPI routes, middleware, error mapping
│   ├── analytics/                SQL builders + query layer
│   ├── ingestion/                collector, Redis Streams queue, batch consumer
│   ├── config.py                 validated settings from the environment
│   ├── hashing.py                daily-salted visitor hash
│   ├── tracker_build.py          deterministic minifier
│   ├── storage.py                schema, sites, idempotent event flush
│   └── cli.py                    serve / worker / site commands
├── web/                          Next.js dashboard and Vitest suite
├── tests/                        pytest unit + integration suite
├── docs/architecture.md          deeper design notes
├── docker-compose.yml            API, dashboard, PostgreSQL, Redis
└── Makefile                      install / test / lint / run
```

## License

MIT — see `LICENSE`.
