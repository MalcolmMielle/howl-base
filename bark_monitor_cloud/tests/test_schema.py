"""Schema versioning tests: fresh installs, v1 upgrades, refusals.

Covers: a fresh database reaches the current version, a legacy
pre-versioning (2a/2b) database is stamped v1 and migrated to v2
with its data intact, re-opening is idempotent, and a database
stamped newer than this release is refused loudly (downgrade
protection).
"""

import sqlite3
from pathlib import Path

import pytest

from bark_monitor_cloud.schema import SCHEMA_VERSION, apply_schema


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _version(connection: sqlite3.Connection) -> int:
    row = connection.execute(
        "SELECT value FROM schema_info WHERE key = 'version'"
    ).fetchone()
    return int(row["value"])


class TestFreshDatabase:
    def test_fresh_reaches_current_version(self, tmp_path: Path) -> None:
        connection = _connect(tmp_path / "fresh.db")
        version = apply_schema(connection)
        assert version == SCHEMA_VERSION
        assert _version(connection) == SCHEMA_VERSION

    def test_all_current_tables_exist(self, tmp_path: Path) -> None:
        connection = _connect(tmp_path / "fresh.db")
        apply_schema(connection)
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        expected = {
            "users",
            "devices",
            "events",
            "consents",
            "magic_links",
            "schema_info",
            # v2 (2c):
            "chain_anchors",
            "subscriptions",
            "payments",
            "audio_objects",
            # v11: the waitlist.
            "waitlist",
        }
        assert expected <= tables

    def test_reopen_is_idempotent(self, tmp_path: Path) -> None:
        path = tmp_path / "fresh.db"
        connection = _connect(path)
        first = apply_schema(connection)
        connection.close()
        connection = _connect(path)
        second = apply_schema(connection)
        assert first == second == SCHEMA_VERSION


    def test_devices_has_location_column(self, tmp_path: Path) -> None:
        # v3 (2d) adds a location column to the devices table.
        connection = _connect(tmp_path / "fresh.db")
        apply_schema(connection)
        cols = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(devices)"
            ).fetchall()
        }
        assert "location" in cols


class TestLegacyUpgrade:
    def test_pre_versioning_db_migrated_with_data(
        self, tmp_path: Path
    ) -> None:
        """A 2a/2b database (no schema_info) keeps its rows and gains
        the v2 tables — the rolling-upgrade path for existing hosts."""
        path = tmp_path / "legacy.db"
        connection = sqlite3.connect(path)
        # Hand-build the pre-versioning 2a/2b core tables with data.
        from bark_events import EVENTS_TABLE_TENANT

        connection.executescript(
            """
            CREATE TABLE users (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                email      TEXT NOT NULL UNIQUE,
                tier       TEXT NOT NULL DEFAULT 'free',
                created_at TEXT NOT NULL
            );
            CREATE TABLE devices (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name          TEXT NOT NULL,
                device_token  TEXT NOT NULL UNIQUE,
                pairing_code  TEXT UNIQUE,
                device_uid    TEXT UNIQUE,
                acked_event_id INTEGER NOT NULL DEFAULT 0,
                created_at    TEXT NOT NULL
            );
            """
            + EVENTS_TABLE_TENANT
        )
        connection.execute(
            "INSERT INTO users (email, tier, created_at)"
            " VALUES ('old@x.y', 'free', '2025-01-01T00:00:00+00:00')"
        )
        user_id = connection.execute("SELECT id FROM users").fetchone()[0]
        connection.execute(
            "INSERT INTO devices (user_id, name, device_token, created_at)"
            " VALUES (?, 'legacy-pi', 'tok', '2025-01-01T00:00:00+00:00')",
            (user_id,),
        )
        device_id = connection.execute("SELECT id FROM devices").fetchone()[0]
        connection.execute(
            "INSERT INTO events (device_id, timestamp, kind, payload,"
            " prev_hash, hash) VALUES (?, '2025-01-02T10:00:00+00:00',"
            " 'bark', '{}', 'p', 'h')",
            (device_id,),
        )
        connection.commit()
        connection.close()

        # Open through the app's own path: stamped v1, migrated to v2.
        connection = _connect(path)
        connection.row_factory = sqlite3.Row
        version = apply_schema(connection)
        assert version == SCHEMA_VERSION

        # The pre-versioning data survived the migration.
        user = connection.execute("SELECT * FROM users").fetchone()
        assert user["email"] == "old@x.y"
        events = connection.execute("SELECT * FROM events").fetchall()
        assert len(events) == 1
        # And the v2 column is there (NULL for legacy users).
        assert "mollie_customer_id" in user.keys()
        assert user["mollie_customer_id"] is None

    def test_v1_stamped_db_migrates(self, tmp_path: Path) -> None:
        """An explicit v1 database (as stamped by an earlier 2c dev
        build) migrates forward like a legacy one."""
        path = tmp_path / "v1.db"
        connection = sqlite3.connect(path)
        apply_schema(connection)  # fresh -> current
        # Wind it back to a v1 stamp with the v2+ objects dropped, as a
        # v1-era database would look (one reverse step per migration
        # step after v1).
        connection.executescript(
            """
            DROP TABLE chain_anchors;
            DROP TABLE subscriptions;
            DROP TABLE payments;
            DROP TABLE audio_objects;
            DROP TABLE pdf_meters;
            DROP TABLE commands;
            DROP TABLE waitlist;
            ALTER TABLE users DROP COLUMN mollie_customer_id;
            ALTER TABLE devices DROP COLUMN location;
            ALTER TABLE users DROP COLUMN matrix_id;
            ALTER TABLE users DROP COLUMN matrix_room_id;
            ALTER TABLE users DROP COLUMN matrix_notify_at;
            ALTER TABLE users DROP COLUMN matrix_cursor;
            ALTER TABLE devices DROP COLUMN last_seen;
            ALTER TABLE devices DROP COLUMN recording_state;
            ALTER TABLE users DROP COLUMN email_notify_enabled;
            ALTER TABLE users DROP COLUMN email_cursor;
            ALTER TABLE users DROP COLUMN email_notify_at;
            ALTER TABLE users DROP COLUMN email_digest_hour;
            ALTER TABLE users DROP COLUMN email_digest_tz;
            ALTER TABLE users DROP COLUMN email_digest_minutes;
            ALTER TABLE users DROP COLUMN role;
            UPDATE schema_info SET value = '1' WHERE key = 'version';
            """
        )
        connection.commit()
        connection.close()

        connection = _connect(path)
        version = apply_schema(connection)
        assert version == SCHEMA_VERSION
        # The v2 tables are back.
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {"chain_anchors", "subscriptions", "payments", "audio_objects"} <= (
            tables
        )
        # ... and so is the v6 Matrix layer.
        assert "commands" in tables
        user_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(users)").fetchall()
        }
        assert "matrix_id" in user_columns
        # ... and the v10 role column, defaulting to the free tier.
        assert "role" in user_columns
        connection.execute(
            "INSERT INTO users (email, created_at)"
            " VALUES ('r@x.y', '2025-01-01T00:00:00+00:00')"
        )
        role = connection.execute("SELECT role FROM users").fetchone()
        assert role["role"] == "user"


class TestDowngradeRefused:
    def test_newer_version_refused(self, tmp_path: Path) -> None:
        """A database from a newer release must not be opened: refuse
        loudly instead of silently corrupting it."""
        path = tmp_path / "future.db"
        connection = sqlite3.connect(path)
        apply_schema(connection)
        connection.execute(
            "UPDATE schema_info SET value = ? WHERE key = 'version'",
            (str(SCHEMA_VERSION + 1),),
        )
        connection.commit()
        connection.close()

        connection = _connect(path)
        with pytest.raises(RuntimeError, match="newer than this"):
            apply_schema(connection)
