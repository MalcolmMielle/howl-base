"""SQLite-backed persistence for the cloud app.

Production runs Postgres; the app talks to it through the same SQL
interface used here. Tests and small deployments use this SQLite
engine, so the whole app can be exercised without external services.
"""

from __future__ import annotations

from datetime import datetime, timezone

import sqlite3

from bark_events import EVENTS_TABLE_TENANT

# Account-side tables. The events table itself comes from the shared
# bark-events package (tenant variant: device scope + ingest dedup
# UNIQUE). day_totals is NOT stored: the cloud derives day totals
# from the verified events on read (``day_totals_from_events``), so
# dashboard numbers are recomputable from the chain. A device can
# push the same day repeatedly; only the dedup'd events land.
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT NOT NULL UNIQUE,
    tier       TEXT NOT NULL DEFAULT 'free',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    device_token  TEXT NOT NULL UNIQUE,
    pairing_code  TEXT UNIQUE,
    device_uid    TEXT UNIQUE,
    acked_event_id INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);

{events_table}

CREATE TABLE IF NOT EXISTS consents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id   INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    audio_consent INTEGER NOT NULL DEFAULT 0,
    granted_at  TEXT,
    withdrawn_at TEXT
);
CREATE TABLE IF NOT EXISTS magic_links (
    token      TEXT PRIMARY KEY,
    email      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
""".format(events_table=EVENTS_TABLE_TENANT)

def utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


def init_db(path: str) -> sqlite3.Connection:
    """Open (and create) the database, applying the schema."""
    # check_same_thread=False: FastAPI serves requests from a
    # thread pool, so the connection must be usable across threads.
    # Writes are serialized by the GIL per-statement; commits stay
    # atomic. Production Postgres handles this natively.
    connection = sqlite3.connect(path, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript(SCHEMA)
    connection.commit()
    return connection


def iso(dt: datetime) -> str:
    return dt.isoformat()


def from_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)
