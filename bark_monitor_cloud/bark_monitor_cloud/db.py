"""SQLite-backed persistence for the cloud app.

Production runs Postgres; the app talks to it through the same SQL
interface used here. Tests and small deployments use this SQLite
engine, so the whole app can be exercised without external services.

Thread safety: FastAPI serves sync endpoints from a threadpool, and a
single sqlite3.Connection shared across threads corrupts cursor state
(InterfaceError) when requests interleave — the dashboard fires
several reads in parallel. Connections are therefore per-thread,
opened lazily against the same file, with WAL so readers never block
the writer and a busy timeout for write contention.

The schema itself is versioned and migrated by
`bark_monitor_cloud.schema` (see its version log).
"""

from __future__ import annotations

from datetime import datetime, timezone

import sqlite3
import threading

from bark_monitor_cloud.schema import apply_schema

# The schema is versioned in schema.py: v1 = the 2a/2b layout, v2 =
# 2c billing/retention/audio tables. The events table itself comes from
# the shared bark-events package (tenant variant: device scope +
# ingest dedup UNIQUE); day_totals is NOT stored — the cloud derives
# day totals from the verified events on read, so dashboard numbers
# stay recomputable from the chain.


def utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


class ThreadLocalDb:
    """Per-thread SQLite connection facade over one database file.

    A single sqlite3.Connection shared across FastAPI's threadpool
    corrupts cursor state when requests interleave (InterfaceError,
    intermittent 500s — the dashboard fires parallel reads). One
    connection per thread, WAL so readers never block the writer,
    busy_timeout for write contention.
    """

    def __init__(self, path: str) -> None:
        self._path = path
        self._local = threading.local()
        # Schema is applied once, up front, on this main connection.
        main = self._new_connection()
        self.schema_version = apply_schema(main)
        main.commit()

    def _new_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _conn(self) -> sqlite3.Connection:
        existing: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if existing is None:
            existing = self._new_connection()
            self._local.conn = existing
        return existing

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        return self._conn().execute(sql, params)

    def executemany(self, sql: str, rows: list[tuple]) -> sqlite3.Cursor:
        return self._conn().executemany(sql, rows)

    def commit(self) -> None:
        self._conn().commit()

    def rollback(self) -> None:
        self._conn().rollback()

    def close(self) -> None:
        connection: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if connection is not None:
            connection.close()
            self._local.conn = None

    @property
    def path(self) -> str:
        return self._path


def init_db(path: str) -> ThreadLocalDb:
    """Open (and create) the database, applying the schema."""
    return ThreadLocalDb(path)


def iso(dt: datetime) -> str:
    return dt.isoformat()


def from_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)
