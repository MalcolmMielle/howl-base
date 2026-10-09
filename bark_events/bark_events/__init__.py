"""The shared event-log contract for bark_monitor.

This package is the single source of truth for the event protocol
used by both sides of the system:

- the **device** (``bark_monitor.storage.event_store.EventStore``) is
  the source of truth: it appends events and maintains day aggregates;
- the **cloud** (``bark-monitor-cloud``) is a multi-tenant mirror that
  re-verifies every pushed chain segment and derives day totals from
  the verified events.

Both sides must hash identically, so the hashing lives here once.

STABILITY CONTRACT: ``hash_event``/``canonical_payload``/``GENESIS_HASH``
are a serialization format, not code style. Any change invalidates every
chain ever recorded. ``tests/test_protocol.py`` pins the algorithm with
golden vectors; treat a golden-vector failure as "you are breaking every
existing recording", not as a test to update.
"""

import hashlib
import json
from enum import StrEnum
from typing import Any

GENESIS_HASH = "0" * 64
"""prev_hash of the first event: the chain start."""

FIELD_SEPARATOR = b"\x1f"
"""Separator between hash input fields (never appears in the fields)."""

EVENT_KIND_BARK = "bark"
EVENT_KIND_ACTIVITY = "activity"
EVENT_KIND_RECORDING_START = "recording_start"
EVENT_KIND_RECORDING_STOP = "recording_stop"


class DeviceState(StrEnum):
    """What a device's recorder is doing — the one state type shared
    by the device, the cloud, and the dashboard.

    The device's command poller reads the recorder it lives with and
    reports the first three with every ``GET /devices/commands``
    long-poll; the cloud stores that in ``devices.recording_state``
    and derives the last two from liveness: OFFLINE = the poller has
    not been heard from recently (commands cannot be delivered),
    UNKNOWN = online but its recorder predates state reporting. Like
    the event kinds above, the strings are wire contract, so they
    live here once — neither side spells them by hand.
    """

    RECORDING = "recording"
    PAUSED = "paused"
    STOPPED = "stopped"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


def device_state(value: str | None) -> DeviceState:
    """Parse a state from the wire or the database.

    Anything missing or unparseable — a legacy recorder that sends no
    state, a state this server does not know yet — maps to UNKNOWN:
    the honest answer, and a degradation that keeps the system working
    instead of failing the poll.
    """
    if value is None:
        return DeviceState.UNKNOWN
    try:
        return DeviceState(value)
    except ValueError:
        return DeviceState.UNKNOWN


def canonical_payload(payload: dict[str, Any]) -> str:
    """Stable JSON encoding so identical payloads hash identically."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def hash_event(timestamp: str, kind: str, payload: str, prev_hash: str) -> str:
    """Hash one event: sha256(timestamp 0x1f kind 0x1f payload 0x1f prev_hash).

    :param timestamp: ISO 8601 string, timezone-aware.
    :param payload: canonical JSON string (see `canonical_payload`).
    """
    digest = hashlib.sha256()
    digest.update(timestamp.encode("utf-8"))
    digest.update(FIELD_SEPARATOR)
    digest.update(kind.encode("utf-8"))
    digest.update(FIELD_SEPARATOR)
    digest.update(payload.encode("utf-8"))
    digest.update(FIELD_SEPARATOR)
    digest.update(prev_hash.encode("utf-8"))
    return digest.hexdigest()


def verify_segment(
    events: list[dict[str, Any]], expected_prev: str
) -> str | None:
    """Verify a chain segment starting after `expected_prev`.

    Used by the cloud for incremental pushes: the device sends only the
    events after its acked head. Returns the new head hash on success,
    None on any mismatch. An empty segment trivially verifies and
    returns `expected_prev`.
    """
    current = expected_prev
    for event in events:
        if event["prev_hash"] != current:
            return None
        if (
            hash_event(
                event["timestamp"], event["kind"], event["payload"], event["prev_hash"]
            )
            != event["hash"]
        ):
            return None
        current = event["hash"]
    return current


def verify_chain(events: list[dict[str, Any]]) -> bool:
    """Verify a full chain from genesis (list of events, oldest first).

    Each event dict must carry ``timestamp``, ``kind``, ``payload``
    (the canonical JSON string), ``prev_hash`` and ``hash``. True means
    no event in the sequence was modified or removed.
    """
    if not events:
        return True
    return verify_segment(events, GENESIS_HASH) is not None


def day_totals_from_events(events: list[dict[str, Any]]) -> dict[str, int]:
    """Derive barking seconds per day from a verified event list.

    Shared by both sides so dashboard numbers are recomputable from
    the chain: the device materializes its `days` table this way, the
    cloud rebuilds day totals from the verified mirror. Bark events
    carry the local day key in their payload; activity events never
    count toward day totals (they used to double-count in the legacy
    JSON state).
    """
    days: dict[str, int] = {}
    for event in events:
        if event["kind"] != EVENT_KIND_BARK:
            continue
        payload = json.loads(event["payload"])
        seconds = int(payload.get("seconds", 0))
        if seconds <= 0:
            continue
        day = payload.get("day")
        if day is None:
            # Legacy events recorded before the day-in-payload protocol:
            # skip rather than guess a timezone server-side.
            continue
        days[day] = days.get(day, 0) + seconds
    return days


# ---------------------------------------------------------------------------
# Shared DDL
# ---------------------------------------------------------------------------

EVENTS_TABLE_BARE = """
CREATE TABLE IF NOT EXISTS events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    kind      TEXT NOT NULL,
    payload   TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash      TEXT NOT NULL
);
"""

EVENTS_TABLE_TENANT = """
CREATE TABLE IF NOT EXISTS events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    timestamp TEXT NOT NULL,
    kind      TEXT NOT NULL,
    payload   TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash      TEXT NOT NULL,
    UNIQUE (device_id, timestamp, kind, payload)
);
"""
"""Tenant variant: adds the device scope and the ingest dedup.

The UNIQUE constraint is the cloud's idempotency mechanism for
at-least-once pushes (retries re-insert the same events). It must
NOT exist on the device: there, a duplicate insert is a bug to
surface, not a retry to swallow.
"""

DAYS_TABLE_BARE = """
CREATE TABLE IF NOT EXISTS days (
    day             TEXT PRIMARY KEY,
    seconds_barked  INTEGER NOT NULL
);
"""
