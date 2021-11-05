# Architecture notes

## Why a separate collector and consumer

The `/collect` path is intentionally trivial: validate, hash, enqueue. It performs no database
write, so a traffic spike turns into a longer Redis stream rather than lock contention on
PostgreSQL. The consumer is a separate loop that can run inside the API process
(`PULSE_WORKER_INLINE=true`, the default for a single node) or as its own deployment
(`pulse worker`) when ingestion needs to scale out.

## Delivery semantics

```text
XADD ──► XREADGROUP (message enters the consumer's PEL)
           │
           ├── transaction: INSERT ... ON CONFLICT DO NOTHING
           │                recompute affected daily rollups
           │
           └── XACK (message leaves the PEL)
```

If the process dies after the insert but before `XACK`, the message stays in the pending
entries list. After `PULSE_CLAIM_IDLE_MS` of idleness another consumer claims it with
`XAUTOCLAIM` and replays it. The insert is idempotent, so the replay cannot double count.

The memory queue implements the same PEL semantics (pending map, delivery counters, idle
reclaim), which is why the queue contract tests run unchanged against both implementations.

## Poison messages

A row can be permanently un-storable: the most common case is an event for a site that was
deleted while the event waited in the stream, which fails the foreign key. A batch-level
failure of that kind is retried row by row in its own transaction. A row is dead-lettered only
after it has actually been attempted and the database rejected it with a constraint error, so
transient failures always leave it pending and a database outage is retried rather than
dropped. Dead letters are acknowledged, counted in `stats.dead_lettered`, and logged with the
reason. A single poison row can never block the healthy rows batched with it.

## Storage adapter

SQLAlchemy's asyncio extension requires `greenlet`, which is not part of the standard library
or of every deployment's base image. Pulse instead wraps a **synchronous** SQLAlchemy engine on
one dedicated worker thread and exposes a small async facade (`begin()`, `connect()`,
`execute()`). Every statement for one transaction runs on the same thread, which is exactly
what SQLite's `check_same_thread` requires, and the event loop never blocks on I/O.

Consequence: database work is serialized within a process. For a single-node analytics service
this is a feature, not a bug — it removes write contention and makes the rollup rebuild
deterministic. Scale out horizontally with several API processes sharing PostgreSQL and Redis;
the idempotent insert keeps them consistent.

## Rollups

`site_daily_rollups` is rebuilt from `events` for every affected `(site_id, day)` inside the
same transaction as the insert:

```sql
INSERT INTO site_daily_rollups (site_id, day, pageviews, events)
SELECT site_id, :day, SUM(...), SUM(...) FROM events WHERE ... GROUP BY site_id
ON CONFLICT (site_id, day) DO UPDATE SET
  pageviews = excluded.pageviews, events = excluded.events
```

Recomputing instead of incrementing makes the rollup idempotent: replaying a batch produces the
same values. The events table remains the source of truth; the rollup is a cheap aggregate for
future dashboards and exports.

## Sessionization window

Sessions are computed per site and per visitor hash over pageviews in the requested range:

```sql
LAG(occurred_at_ms) OVER (PARTITION BY visitor_hash ORDER BY occurred_at_ms)
```

A gap strictly greater than `PULSE_SESSION_TIMEOUT_MINUTES * 60 * 1000` starts a new session.
Boundary case: at exactly 30 minutes the session continues; at 30 minutes + 1 ms it splits.
Sessions are truncated by the requested range, which is documented behaviour and matches how
other self-hosted analytics tools report.

## Funnels

Each step is one CTE. Step *k* joins step *k−1* on the visitor hash and requires a strictly
later timestamp. For *k ≥ 2* the query also joins step 0 to enforce the conversion window
relative to the entry event. The generator emits one predicate per step and binds every value,
so funnel definitions cannot inject SQL.

Strict ordering at millisecond resolution means two events written in the same millisecond
cannot form a consecutive funnel pair. That is deliberate: it avoids counting a single event
twice as two steps.

## Frontend

The dashboard is a client-rendered App Router application behind `/api/pulse/[...path]`, a
Next.js route handler that forwards to FastAPI with the server-only admin token. Client
components only ever talk to their own origin.

* `useAsync` wraps every request with loading, error and reload state.
* `ErrorBoundary` catches render failures per layout and offers a reset.
* Charts are hand-written SVG; there is no charting dependency.
* CSS is hand-written with a responsive grid and a `760px` breakpoint.
