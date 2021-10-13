"""Persistence layer.

A single SQL dialect-neutral schema is used. Timestamps are stored as epoch milliseconds
(BIGINT), which keeps date bucketing, session gaps and ordering identical on PostgreSQL and
SQLite. SQLite is the supported local/test mode and PostgreSQL is the production target.
"""

from __future__ import annotations

import asyncio
import functools
import json
import secrets
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import bindparam, create_engine, event, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError

from pulse.errors import NotFound, PermanentStorageError, SiteConflict, StorageError
from pulse.logging import get_logger

LOGGER = get_logger(__name__)


class ResultSet:
    """Materialized query result, safe to consume from the event-loop thread."""

    def __init__(self, rows: list[Any], rowcount: int = 0) -> None:
        self._rows = rows
        self.rowcount = rowcount

    def mappings(self) -> ResultSet:
        return self

    def all(self) -> list[Any]:
        return self._rows

    def first(self) -> Any | None:
        return self._rows[0] if self._rows else None

    def scalar_one(self) -> Any:
        if not self._rows:
            raise LookupError("query returned no rows")
        return next(iter(self._rows[0].values()))


def _execute(connection: Connection, statement: Any, params: Any) -> ResultSet:
    result = connection.execute(statement, params) if params is not None else connection.execute(statement)
    rowcount = int(result.rowcount) if result.rowcount is not None and result.rowcount >= 0 else 0
    if not result.returns_rows:
        return ResultSet([], rowcount=rowcount)
    return ResultSet(result.mappings().all(), rowcount=rowcount)


class _AsyncConnection:
    def __init__(self, adapter: DatabaseEngine, connection: Connection) -> None:
        self._adapter = adapter
        self._connection = connection

    async def execute(self, statement: Any, params: Any = None) -> ResultSet:
        return await self._adapter.run(_execute, self._connection, statement, params)


class _ConnectionContext:
    def __init__(self, adapter: DatabaseEngine) -> None:
        self._adapter = adapter
        self._context: Any = None

    async def __aenter__(self) -> _AsyncConnection:
        self._context = self._adapter.raw.connect()
        connection = await self._adapter.run(self._context.__enter__)
        return _AsyncConnection(self._adapter, connection)

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self._adapter.run(self._context.__exit__, exc_type, exc, traceback)


class _TransactionContext:
    def __init__(self, adapter: DatabaseEngine) -> None:
        self._adapter = adapter
        self._context: Any = None

    async def __aenter__(self) -> _AsyncConnection:
        self._context = self._adapter.raw.begin()
        connection = await self._adapter.run(self._context.__enter__)
        return _AsyncConnection(self._adapter, connection)

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self._adapter.run(self._context.__exit__, exc_type, exc, traceback)


class DatabaseEngine:
    """Async facade over a synchronous SQLAlchemy engine.

    Every statement runs on one dedicated worker thread, which keeps SQLite's
    single-writer guarantees and thread affinity intact while the HTTP layer stays fully
    asynchronous. Driver imports stay lazy: SQLite works out of the box, PostgreSQL needs
    the optional `psycopg` extra.
    """

    def __init__(self, url: str) -> None:
        self.url = url
        connect_args: dict[str, Any] = {}
        if url.startswith("sqlite"):
            connect_args["timeout"] = 30
        self.raw: Engine = create_engine(
            url, pool_pre_ping=True, future=True, connect_args=connect_args
        )
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pulse-db")

    @property
    def dialect(self) -> Any:
        return self.raw.dialect

    @property
    def sync_engine(self) -> Engine:
        return self.raw

    async def run(self, function: Any, *args: Any) -> Any:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._worker, functools.partial(function, *args))

    def connect(self) -> _ConnectionContext:
        return _ConnectionContext(self)

    def begin(self) -> _TransactionContext:
        return _TransactionContext(self)

    async def dispose(self) -> None:
        try:
            await self.run(self.raw.dispose)
        finally:
            self._worker.shutdown(wait=False)


def utc_now_ms() -> int:
    return int(time.time() * 1000)


def to_iso(timestamp_ms: int) -> str:
    return (
        datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS sites (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        domain TEXT NOT NULL,
        public_key TEXT NOT NULL UNIQUE,
        allowed_origins TEXT NOT NULL DEFAULT '',
        archived INTEGER NOT NULL DEFAULT 0,
        created_at_ms BIGINT NOT NULL,
        updated_at_ms BIGINT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS events (
        id TEXT PRIMARY KEY,
        site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        path TEXT NOT NULL,
        name TEXT,
        referrer_host TEXT,
        utm_source TEXT,
        utm_medium TEXT,
        utm_campaign TEXT,
        visitor_hash TEXT NOT NULL,
        browser TEXT NOT NULL,
        os TEXT NOT NULL,
        viewport_bucket TEXT,
        language TEXT,
        occurred_at_ms BIGINT NOT NULL,
        received_at_ms BIGINT NOT NULL,
        props_json TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_events_site_time ON events (site_id, occurred_at_ms)",
    """
    CREATE INDEX IF NOT EXISTS idx_events_site_visitor_time
    ON events (site_id, visitor_hash, occurred_at_ms)
    """,
    "CREATE INDEX IF NOT EXISTS idx_events_site_name ON events (site_id, name, occurred_at_ms)",
    """
    CREATE TABLE IF NOT EXISTS site_daily_rollups (
        site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
        day TEXT NOT NULL,
        pageviews INTEGER NOT NULL DEFAULT 0,
        events INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (site_id, day)
    )
    """,
)


def normalize_database_url(url: str) -> str:
    """Normalize DSN aliases onto the synchronous drivers this service uses.

    `sqlite+aiosqlite://` is accepted as an alias for the plain SQLite driver, and the
    common PostgreSQL DSNs are mapped onto psycopg 3.
    """
    if url.startswith("sqlite+aiosqlite://"):
        return "sqlite://" + url[len("sqlite+aiosqlite://") :]
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql+psycopg://" + url[len("postgresql+asyncpg://") :]
    return url


def new_site_id() -> str:
    return "site_" + secrets.token_hex(8)


def new_public_key() -> str:
    return "pk_" + secrets.token_hex(12)


ROLLUP_REBUILD_SQL = """
    INSERT INTO site_daily_rollups (site_id, day, pageviews, events)
    SELECT site_id,
           :day,
           COALESCE(SUM(CASE WHEN kind = 'pageview' THEN 1 ELSE 0 END), 0),
           COALESCE(SUM(CASE WHEN kind = 'event' THEN 1 ELSE 0 END), 0)
    FROM events
    WHERE site_id = :site_id
      AND occurred_at_ms >= :day_start_ms
      AND occurred_at_ms < :day_end_ms
    GROUP BY site_id
    ON CONFLICT (site_id, day) DO UPDATE SET
        pageviews = excluded.pageviews,
        events = excluded.events
"""


def day_key(timestamp_ms: int) -> str:
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC).strftime("%Y-%m-%d")


def _day_params(site_id: str, day: str) -> dict[str, Any]:
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC)
    start_ms = int(start.timestamp() * 1000)
    return {
        "site_id": site_id,
        "day": day,
        "day_start_ms": start_ms,
        "day_end_ms": start_ms + 86_400_000,
    }


def encode_props(props: dict[str, Any] | None) -> str | None:
    if not props:
        return None
    return json.dumps(props, separators=(",", ":"), sort_keys=True)


class Database:
    """Async persistence gateway used by ingestion and analytics."""

    def __init__(self, url: str) -> None:
        self.url = normalize_database_url(url)
        self.engine = DatabaseEngine(self.url)
        if self.engine.dialect.name == "sqlite":
            event.listen(self.engine.sync_engine, "connect", _sqlite_on_connect)

    @property
    def dialect(self) -> str:
        return self.engine.dialect.name

    async def initialize(self) -> None:
        try:
            async with self.engine.begin() as conn:
                for statement in SCHEMA_STATEMENTS:
                    await conn.execute(text(statement))
        except SQLAlchemyError as exc:
            LOGGER.error("schema_initialization_failed", extra={"fields": {"error": str(exc)}})
            raise StorageError("Unable to initialize the analytics schema") from exc

    async def close(self) -> None:
        await self.engine.dispose()

    async def health(self) -> str:
        try:
            async with self.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return "ok"
        except SQLAlchemyError:
            return "unavailable"

    # -- sites -----------------------------------------------------------------

    async def create_site(
        self,
        *,
        name: str,
        domain: str,
        allowed_origins: Sequence[str] = (),
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        timestamp = utc_now_ms() if now_ms is None else now_ms
        site = {
            "id": new_site_id(),
            "name": name,
            "domain": domain,
            "public_key": new_public_key(),
            "allowed_origins": ",".join(allowed_origins),
            "archived": 0,
            "created_at_ms": timestamp,
            "updated_at_ms": timestamp,
        }
        try:
            async with self.engine.begin() as conn:
                existing = await conn.execute(
                    text("SELECT id FROM sites WHERE domain = :domain AND archived = 0"),
                    {"domain": domain},
                )
                if existing.first() is not None:
                    raise SiteConflict(f"A site for {domain} already exists")
                await conn.execute(
                    text(
                        """
                        INSERT INTO sites (
                            id, name, domain, public_key, allowed_origins, archived,
                            created_at_ms, updated_at_ms
                        ) VALUES (
                            :id, :name, :domain, :public_key, :allowed_origins, :archived,
                            :created_at_ms, :updated_at_ms
                        )
                        """
                    ),
                    site,
                )
        except SQLAlchemyError as exc:
            LOGGER.error("site_create_failed", extra={"fields": {"error": str(exc)}})
            raise StorageError("Unable to create the site") from exc
        return self._site_row(site)

    async def list_sites(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM sites"
        if not include_archived:
            query += " WHERE archived = 0"
        query += " ORDER BY created_at_ms ASC"
        try:
            async with self.engine.connect() as conn:
                rows = (await conn.execute(text(query))).mappings().all()
        except SQLAlchemyError as exc:
            raise StorageError("Unable to list sites") from exc
        return [self._site_row(dict(row)) for row in rows]

    async def get_site(self, site_id: str) -> dict[str, Any]:
        try:
            async with self.engine.connect() as conn:
                row = (
                    await conn.execute(
                        text("SELECT * FROM sites WHERE id = :id"), {"id": site_id}
                    )
                ).mappings().first()
        except SQLAlchemyError as exc:
            raise StorageError("Unable to load the site") from exc
        if row is None:
            raise NotFound("Site not found")
        return self._site_row(dict(row))

    async def get_site_by_key(self, public_key: str) -> dict[str, Any] | None:
        try:
            async with self.engine.connect() as conn:
                row = (
                    await conn.execute(
                        text("SELECT * FROM sites WHERE public_key = :key AND archived = 0"),
                        {"key": public_key},
                    )
                ).mappings().first()
        except SQLAlchemyError as exc:
            raise StorageError("Unable to resolve the site key") from exc
        return None if row is None else self._site_row(dict(row))

    async def update_site(
        self,
        site_id: str,
        *,
        name: str | None = None,
        domain: str | None = None,
        allowed_origins: Sequence[str] | None = None,
        archived: bool | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        current = await self.get_site(site_id)
        if allowed_origins is None:
            origins = ",".join(current["allowed_origins"])
        else:
            origins = ",".join(allowed_origins)
        updated = {
            "id": site_id,
            "name": current["name"] if name is None else name,
            "domain": current["domain"] if domain is None else domain,
            "allowed_origins": origins,
            "archived": int(current["archived"] if archived is None else archived),
            "updated_at_ms": utc_now_ms() if now_ms is None else now_ms,
        }
        try:
            async with self.engine.begin() as conn:
                if domain is not None and domain != current["domain"]:
                    clash = await conn.execute(
                        text(
                            """
                            SELECT id FROM sites
                            WHERE domain = :domain AND archived = 0 AND id <> :id
                            """
                        ),
                        {"domain": domain, "id": site_id},
                    )
                    if clash.first() is not None:
                        raise SiteConflict(f"A site for {domain} already exists")
                await conn.execute(
                    text(
                        """
                        UPDATE sites
                        SET name = :name, domain = :domain, allowed_origins = :allowed_origins,
                            archived = :archived, updated_at_ms = :updated_at_ms
                        WHERE id = :id
                        """
                    ),
                    updated,
                )
        except SiteConflict:
            raise
        except SQLAlchemyError as exc:
            raise StorageError("Unable to update the site") from exc
        return await self.get_site(site_id)

    async def rotate_site_key(self, site_id: str, *, now_ms: int | None = None) -> dict[str, Any]:
        await self.get_site(site_id)
        key = new_public_key()
        try:
            async with self.engine.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE sites SET public_key = :key, updated_at_ms = :ts WHERE id = :id"
                    ),
                    {"key": key, "ts": utc_now_ms() if now_ms is None else now_ms, "id": site_id},
                )
        except SQLAlchemyError as exc:
            raise StorageError("Unable to rotate the site key") from exc
        return await self.get_site(site_id)

    async def delete_site(self, site_id: str) -> None:
        await self.get_site(site_id)
        try:
            async with self.engine.begin() as conn:
                await conn.execute(text("DELETE FROM events WHERE site_id = :id"), {"id": site_id})
                await conn.execute(
                    text("DELETE FROM site_daily_rollups WHERE site_id = :id"), {"id": site_id}
                )
                await conn.execute(text("DELETE FROM sites WHERE id = :id"), {"id": site_id})
        except SQLAlchemyError as exc:
            raise StorageError("Unable to delete the site") from exc

    # -- ingestion ---------------------------------------------------------------

    async def insert_events(self, rows: Sequence[dict[str, Any]]) -> int:
        """Insert a batch idempotently and update the daily rollups.

        Returns the number of newly inserted events. Duplicate ids are ignored, so a
        consumer that redelivers a message after a crash cannot double count traffic.
        """
        if not rows:
            return 0
        unique: dict[str, dict[str, Any]] = {}
        for row in rows:
            unique.setdefault(str(row["id"]), row)
        ids = list(unique)
        inserted = 0
        try:
            async with self.engine.begin() as conn:
                existing_query = text("SELECT id FROM events WHERE id IN :ids").bindparams(
                    bindparam("ids", expanding=True)
                )
                existing = await conn.execute(existing_query, {"ids": ids})
                seen = {str(row["id"]) for row in existing.all()}
                fresh = [row for row in unique.values() if row["id"] not in seen]
                if not fresh:
                    return 0
                insert_result = await conn.execute(
                    text(
                        """
                        INSERT INTO events (
                            id, site_id, kind, path, name, referrer_host, utm_source,
                            utm_medium, utm_campaign, visitor_hash, browser, os,
                            viewport_bucket, language, occurred_at_ms, received_at_ms,
                            props_json
                        ) VALUES (
                            :id, :site_id, :kind, :path, :name, :referrer_host, :utm_source,
                            :utm_medium, :utm_campaign, :visitor_hash, :browser, :os,
                            :viewport_bucket, :language, :occurred_at_ms, :received_at_ms,
                            :props_json
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    fresh,
                )
                inserted = int(insert_result.rowcount or 0)
                touched = {
                    (str(row["site_id"]), day_key(int(row["occurred_at_ms"])))
                    for row in unique.values()
                }
                for site_id, day in sorted(touched):
                    await conn.execute(text(ROLLUP_REBUILD_SQL), _day_params(site_id, day))
        except (IntegrityError, DataError) as exc:
            LOGGER.warning(
                "batch_insert_rejected",
                extra={"fields": {"error": type(exc).__name__, "batch_size": len(rows)}},
            )
            raise PermanentStorageError(
                "The batch was rejected by a storage constraint"
            ) from exc
        except SQLAlchemyError as exc:
            LOGGER.error(
                "batch_insert_failed",
                extra={"fields": {"error": str(exc), "batch_size": len(rows)}},
            )
            raise StorageError("Unable to persist the ingested batch") from exc
        return inserted

    async def count_events(self, site_id: str | None = None) -> int:
        query = "SELECT COUNT(*) FROM events"
        params: dict[str, Any] = {}
        if site_id is not None:
            query += " WHERE site_id = :site_id"
            params["site_id"] = site_id
        async with self.engine.connect() as conn:
            return int((await conn.execute(text(query), params)).scalar_one())

    async def rollup_totals(self, site_id: str) -> list[dict[str, Any]]:
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        """
                        SELECT day, pageviews, events FROM site_daily_rollups
                        WHERE site_id = :site_id ORDER BY day ASC
                        """
                    ),
                    {"site_id": site_id},
                )
            ).mappings().all()
        return [dict(row) for row in rows]

    @staticmethod
    def _site_row(row: dict[str, Any]) -> dict[str, Any]:
        origins = str(row.get("allowed_origins") or "")
        return {
            "id": row["id"],
            "name": row["name"],
            "domain": row["domain"],
            "public_key": row["public_key"],
            "allowed_origins": [item for item in origins.split(",") if item],
            "archived": bool(row["archived"]),
            "created_at": to_iso(int(row["created_at_ms"])),
            "updated_at": to_iso(int(row["updated_at_ms"])),
        }


def _sqlite_on_connect(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.execute("PRAGMA busy_timeout = 30000")
    cursor.close()
