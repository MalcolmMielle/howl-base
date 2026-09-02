"""SQLite backed append-only event store with a tamper-evident hash chain.

Design
------
- One SQLite database per output folder (``recording.db``), WAL mode so
  the API/bot threads can read while the recorder thread writes.
- ``events`` is append-only. Each row carries ``prev_hash`` and
  ``hash``; ``hash`` covers the identity and the payload of the event
  plus the hash of its predecessor. Editing or deleting any row breaks
  every hash after it, which `EventStore.verify_chain` detects.
- ``days`` is a materialized aggregate (barking seconds per day) so
  the API and the bots read a day total with a single indexed lookup
  instead of scanning the event log.
- Timestamps are stored as ISO 8601 UTC *with* timezone offset. Day
  keys are ``%Y-%m-%d`` of the local timezone (the day a user
  experienced), recomputed from the UTC instant on load.

Concurrency: the recorder thread is the only writer. `append` is
serialized by the SQLite lock. Readers use separate connections in
WAL mode and never block the writer.
"""

import hashlib
import json

import jsonpickle
import tempfile
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
"""Bump when the schema changes; add a migration branch in _migrate."""

GENESIS_HASH = "0" * 64
"""prev_hash of the first event: the chain start."""

EVENT_KIND_BARK = "bark"
EVENT_KIND_ACTIVITY = "activity"
EVENT_KIND_RECORDING_START = "recording_start"
EVENT_KIND_RECORDING_STOP = "recording_stop"


def _utcnow() -> datetime:
    # Timezone-aware UTC "now": every timestamp in the store is tz-aware.
    return datetime.now(tz=timezone.utc)


def _local_day(timestamp: datetime) -> str:
    """Day key of an instant in the timezone it occurred in.

    The day key must reflect the day the *user* experienced: an event
    at 23:30 local time belongs to the local date, not the UTC date.
    """
    if timestamp.tzinfo is None:
        # Legacy naive timestamp: assume it was recorded in local time.
        timestamp = timestamp.astimezone()
    return timestamp.astimezone().strftime("%Y-%m-%d")


def _canonical_payload(payload: dict[str, Any]) -> str:
    # Stable JSON encoding so identical payloads hash identically.
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


class EventStore:
    """Append-only event store for one output folder.

    The store is the source of truth for the recording state. The
    `bark_monitor.recorders.recording.Recording` class is a read model
    over it: reads never mutate, appends never rewrite history.
    """

    def __init__(self, output_folder: Path) -> None:
        self._output_folder = Path(output_folder).absolute()
        self._path = self._output_folder / "recording.db"
        self._output_folder.mkdir(parents=True, exist_ok=True)
        self._init_db()

    # ------------------------------------------------------------------ #
    # schema

    def _connect(self) -> sqlite3.Connection:
        # check_same_thread=False: connections are only used inside the
        # method that opened them, but the store itself may be created
        # and used from different threads over its lifetime.
        connection = sqlite3.connect(self._path, timeout=30, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _init_db(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_info (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            stored = connection.execute(
                "SELECT value FROM schema_info WHERE key = 'version'"
            ).fetchone()
            if stored is None:
                connection.execute(
                    "INSERT INTO schema_info (key, value) VALUES ('version', ?)",
                    (str(SCHEMA_VERSION),),
                )
            else:
                self._migrate(connection, int(stored["value"]))

            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id        INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    kind      TEXT NOT NULL,
                    payload   TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    hash      TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS days (
                    day             TEXT PRIMARY KEY,
                    seconds_barked  INTEGER NOT NULL
                )
                """
            )

    def _migrate(self, connection: sqlite3.Connection, version: int) -> None:
        """Migrate an existing database to the current schema version.

        Migrations are forward-only. Every schema change adds a branch
        here so databases created by older releases keep working.
        """
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database at {self._path} uses schema version {version}, newer "
                f"than this bark_monitor release supports ({SCHEMA_VERSION}). "
                "Update bark_monitor."
            )
        # version == SCHEMA_VERSION: nothing to do.
        # Future migrations: if version < 2: ... ; set version to 2; etc.

    # ------------------------------------------------------------------ #
    # hash chain

    @staticmethod
    def _hash_event(timestamp: str, kind: str, payload: str, prev_hash: str) -> str:
        digest = hashlib.sha256()
        digest.update(timestamp.encode("utf-8"))
        digest.update(b"\x1f")  # field separator
        digest.update(kind.encode("utf-8"))
        digest.update(b"\x1f")
        digest.update(payload.encode("utf-8"))
        digest.update(b"\x1f")
        digest.update(prev_hash.encode("utf-8"))
        return digest.hexdigest()

    def _head_hash(self, connection: sqlite3.Connection) -> str:
        row = connection.execute(
            "SELECT hash FROM events ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return GENESIS_HASH if row is None else row["hash"]

    # ------------------------------------------------------------------ #
    # append

    def append(
        self, kind: str, payload: dict[str, Any], timestamp: datetime | None = None
    ) -> int:
        """Append one event and update the day aggregates.

        :param timestamp: optional explicit timestamp (tz-aware). Mainly
            for tests and migrations; defaults to now.
        :return: the id of the appended event.
        """
        if timestamp is None:
            timestamp = _utcnow()
        elif timestamp.tzinfo is None:
            raise ValueError("event timestamps must be timezone-aware")

        connection = self._connect()
        try:
            with connection:
                prev_hash = self._head_hash(connection)
                ts = timestamp.isoformat()
                payload_text = _canonical_payload(payload)
                hash_ = self._hash_event(ts, kind, payload_text, prev_hash)
                cursor = connection.execute(
                    """
                    INSERT INTO events (timestamp, kind, payload, prev_hash, hash)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (ts, kind, payload_text, prev_hash, hash_),
                )
                event_id = int(cursor.lastrowid)

                if kind == EVENT_KIND_BARK:
                    seconds = int(payload.get("seconds", 0))
                    if seconds > 0:
                        day = _local_day(timestamp)
                        connection.execute(
                            """
                            INSERT INTO days (day, seconds_barked)
                            VALUES (?, ?)
                            ON CONFLICT(day) DO UPDATE SET
                            seconds_barked =
                                seconds_barked + excluded.seconds_barked
                            """,
                            (day, seconds),
                        )
            return event_id
        finally:
            connection.close()

    # ------------------------------------------------------------------ #
    # queries

    def events(self, kind: str | None = None) -> list[dict[str, Any]]:
        """All events, oldest first."""
        with self._connect() as connection:
            if kind is None:
                rows = connection.execute(
                    "SELECT * FROM events ORDER BY id ASC"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM events WHERE kind = ? ORDER BY id ASC", (kind,)
                ).fetchall()
        return [self._row_to_event(row) for row in rows]

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "timestamp": datetime.fromisoformat(row["timestamp"]),
            "kind": row["kind"],
            "payload": json.loads(row["payload"]),
            "prev_hash": row["prev_hash"],
            "hash": row["hash"],
        }

    def barks(self) -> list[dict[str, Any]]:
        """Bark events, oldest first."""
        return self.events(kind=EVENT_KIND_BARK)

    def days(self) -> dict[str, timedelta]:
        """Barking time per local day, from the materialized aggregate."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT day, seconds_barked FROM days ORDER BY day ASC"
            ).fetchall()
        return {row["day"]: timedelta(seconds=row["seconds_barked"]) for row in rows}

    def day_seconds(self, day: str) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT seconds_barked FROM days WHERE day = ?", (day,)
            ).fetchone()
        return 0 if row is None else int(row["seconds_barked"])

    # ------------------------------------------------------------------ #
    # integrity

    def verify_chain(self) -> bool:
        """Check the hash chain from genesis to the last event.

        True means no event was modified or deleted after the fact.
        Used by tests and, in Phase 2, by the evidence report
        generator: a report is only evidence-grade if the chain it was
        built from verifies.
        """
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM events ORDER BY id ASC").fetchall()

        expected_prev = GENESIS_HASH
        for row in rows:
            if row["prev_hash"] != expected_prev:
                return False
            if (
                self._hash_event(
                    row["timestamp"], row["kind"], row["payload"], row["prev_hash"]
                )
                != row["hash"]
            ):
                return False
            expected_prev = row["hash"]
        return True

    def head_hash(self) -> str | None:
        """Hash of the latest event (chain head), None when empty."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT hash FROM events ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return None if row is None else row["hash"]

    # ------------------------------------------------------------------ #
    # sync / backup

    @property
    def path(self) -> Path:
        """Database file path: what backup services should upload."""
        return self._path

    def export_bytes(self) -> bytes:
        """Consistent snapshot of the store as SQLite file bytes.

        Used for cloud backup (Nextcloud/Google Drive): WAL mode keeps
        recent commits in a side file, so copying the main database
        file alone can miss them. `Connection.backup` produces one
        self-contained consistent file instead.
        """

        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        snapshot = sqlite3.connect(tmp_path)
        try:
            source = self._connect()
            try:
                source.backup(snapshot)
            finally:
                source.close()
            snapshot.close()
            return tmp_path.read_bytes()
        finally:
            snapshot.close()
            tmp_path.unlink(missing_ok=True)

    # ------------------------------------------------------------------ #
    # legacy migration

    def migrate_from_legacy_state(
        self, legacy: dict[str, Any], local_tz_days: dict[str, timedelta] | None = None
    ) -> int:
        """Bootstrap the store from an old ``recording.json`` state dict.

        Only used once, when a database does not exist yet but the
        legacy JSON state does. The barking time per day becomes one
        ``bark`` event per day (with an explicit timestamp at local
        noon so the day key matches), activities become ``activity``
        events, and start/end pairs become recording start/stop events.
        Idempotent: events with a duplicate payload and identical
        timestamp are skipped, so re-running a migration is safe.

        :param legacy: decoded legacy state (the attribute dict of the
            old `Recording` object).
        :return: number of events appended.
        """
        appended = 0

        time_barked = legacy.get("_time_barked", {})
        for day_key, total in time_barked.items():
            seconds = int(total.total_seconds())
            if seconds <= 0:
                continue
            # Old day keys were "%d-%m-%Y": parse them back. Keys
            # that are not dates at all (e.g. "today" from very old
            # states) are anchored to the migration day so the barking
            # time is not lost.
            try:
                day = datetime.strptime(day_key, "%d-%m-%Y")
            except ValueError:
                day = datetime.now()
            if self._has_bark_event_for_day(day.strftime("%Y-%m-%d")):
                continue
            # Anchor at local noon: unambiguous mid-day instant whose
            # local day key is the migrated day.
            ts = day.replace(hour=12).astimezone()
            appended += 1
            self.append(
                EVENT_KIND_BARK,
                {"seconds": seconds, "source": "legacy_days"},
                timestamp=ts,
            )

        tracker = legacy.get("_activity_tracker", [])
        decoded: list[tuple[datetime, str, int, str | None, str]] = []
        for raw in tracker:
            if isinstance(raw, dict):
                # old dict-format tracker: {json-encoded-date: label}
                date, label = self._legacy_dict_activity(raw)
                if date is None:
                    continue
                seconds = 0
                uid = None
                audio_path = ""
            elif hasattr(raw, "date"):
                date = raw.date
                label = getattr(raw, "label", "bark")
                duration = getattr(raw, "duration", None)
                seconds = int(duration.total_seconds()) if duration is not None else 0
                uid = getattr(raw, "uid", None)
                audio_path = str(getattr(raw, "audio_path", "") or "")
            else:
                continue
            if date.tzinfo is None:
                date = date.astimezone()
            # Position in the legacy deque: 0 is the newest entry of a
            # deque-era state (appendleft put latest first); keeps the
            # sort stable for activities sharing one timestamp.
            position = len(decoded)
            decoded.append((date, str(label), seconds, uid, audio_path, position))

        # Deque-era states stored activities newest first (appendleft),
        # dict-era states chronologically; sorting by date normalizes
        # both to oldest first. The store must hold activities oldest
        # first because the derived tracker reverses insertion order:
        # it comes out newest first, so `Recording.last_label` is the
        # most recent activity, like the old `_last_label` was.
        # Ties (same timestamp, dict-era dates are unique keys) can
        # only come from a deque: position 0 is the newest entry, so
        # it must sort *last* to stay the newest in the store.
        decoded.sort(key=lambda entry: (entry[0], -entry[5]))
        for date, label, seconds, uid, audio_path, _position in decoded:
            payload = {
                "seconds": seconds,
                "label": label,
                "audio_path": audio_path,
                "source": "legacy_activity",
                "uid": uid,
            }
            if self._has_event(EVENT_KIND_ACTIVITY, date, payload):
                continue
            appended += 1
            self.append(EVENT_KIND_ACTIVITY, payload, timestamp=date)

        start_end = legacy.get("_start_end", [])
        for pair in start_end:
            if isinstance(pair, tuple) and len(pair) == 2:
                start, end = pair
                if start is None:
                    continue
                start = start.astimezone() if start.tzinfo is None else start
                if not self._has_event(EVENT_KIND_RECORDING_START, start, {}):
                    appended += 1
                    self.append(EVENT_KIND_RECORDING_START, {}, timestamp=start)
                if end is not None:
                    end = end.astimezone() if end.tzinfo is None else end
                    if not self._has_event(EVENT_KIND_RECORDING_STOP, end, {}):
                        appended += 1
                        self.append(EVENT_KIND_RECORDING_STOP, {}, timestamp=end)

        return appended

    def _has_bark_event_for_day(self, day: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM days WHERE day = ? LIMIT 1", (day,)
            ).fetchone()
        return row is not None

    @staticmethod
    def _legacy_dict_activity(raw: dict[str, Any]) -> tuple[datetime | None, str]:
        """Decode one entry of the ancient dict-format activity tracker.

        Old states stored the tracker as ``{"json://<encoded date>": label}``.
        """

        for key, label in raw.items():
            try:
                date = jsonpickle.decode(key.replace("json://", ""))
            except Exception:
                continue
            if not isinstance(date, datetime):
                continue
            return date, str(label)
        return None, ""

    def _has_event(
        self, kind: str, timestamp: datetime, payload: dict[str, Any]
    ) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM events WHERE kind = ? AND timestamp = ? AND payload = ?",
                (kind, timestamp.isoformat(), _canonical_payload(payload)),
            ).fetchone()
        return row is not None
