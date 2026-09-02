import json
import sqlite3
import tempfile
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jsonpickle
from fastapi_rss import GUID, Category, CategoryAttrs, Item

from bark_monitor import logger
from bark_monitor.google_sync import BaseSync
from bark_monitor.storage.event_store import (
    EVENT_KIND_ACTIVITY,
    EVENT_KIND_BARK,
    EVENT_KIND_RECORDING_START,
    EVENT_KIND_RECORDING_STOP,
    EventStore,
)


@dataclass(kw_only=True)
class Activity:
    label: str
    date: datetime
    duration: timedelta
    audio_path: Path

    def __post_init__(self) -> None:
        self.uid = str(uuid.uuid4())

    def to_rss_feed_item(self) -> Item:
        return Item(
            # Switch to ispermalink false when issue is resolved
            # https://github.com/sbordeyne/fastapi_rss/issues/13
            guid=GUID(content="http://www.bark.example.com/" + self.uid),
            title="I barked: " + self.label,
            description="This happened on "
            + self.date.isoformat()
            + " for "
            + str(self.duration.seconds)
            + " seconds. Download the recording at the link",
            author="dog@malcolmmielle.phd",
            link="http://www.bark.example.com/",
        )


class Recording:
    """Read model over the append-only event store.

    The store (`bark_monitor.storage.event_store.EventStore`) is the
    source of truth: bark events, recording start/stop, and the daily
    aggregates live in SQLite. This class keeps the same interface the
    bots, web API and RSS feed used with the old JSON state file, but
    every mutation is an append to the store, and every read is
    recomputed from events---no more whole-state merging.

    Legacy ``recording.json`` states are migrated once, automatically,
    on first read when no database exists yet.
    """

    __create_key = object()

    def __init__(self, create_key, output_folder: Path) -> None:
        self._output_folder = Path(output_folder).absolute()
        self._store = EventStore(self._output_folder)

        self._start: datetime | None = None
        self._start_end: list[tuple[datetime, datetime | None]] = []

        assert create_key == Recording.__create_key, (
            "Recording objects must be created using Recording.read"
        )

    # ------------------------------------------------------------------ #
    # construction / migration

    @classmethod
    def read(cls, output_folder: Path, sync_service: BaseSync) -> "Recording":
        """Factory method to load the state.

        Opens the event store in `output_folder` and migrates a legacy
        ``recording.json`` on first use (when the store is empty and
        the legacy file exists). The remote synced state, if any, is
        migrated the same way and does not overwrite anything: events
        are identified by their content, so a device that has seen part
        of the history simply contributes the events it is missing.
        """
        state = Recording(cls.__create_key, output_folder)

        state._migrate_legacy(sync_service)

        return state

    def _migrate_legacy(self, sync_service: BaseSync) -> None:
        """One-time migration of legacy JSON states into the event store.

        - A local ``recording.json`` next to the database is migrated
          when the store has no bark events yet.
        - The remote state from the sync service is migrated the same
          way, every time, until it is empty of unknown events; since
          migration is idempotent (days already present are skipped)
          this cannot duplicate history.
        """

        legacy_path = self._output_folder / "recording.json"
        if legacy_path.exists() and len(self._store.barks()) == 0:
            with legacy_path.open(mode="r") as file:
                legacy = jsonpickle.decode(file.read(), keys=True)
            self._store.migrate_from_legacy_state(self._legacy_dict(legacy))

        remote = sync_service.load_state()
        if remote is not None:
            try:
                remote_state = jsonpickle.decode(remote, keys=True)
                remote_dict = self._legacy_dict(remote_state)
                if remote_dict:
                    self._store.migrate_from_legacy_state(remote_dict)
            except Exception:
                # A malformed remote state must never take the
                # recorder down: log and continue with local history.
                logger.warning("Could not migrate remote synced state; ignoring it")

    @staticmethod
    def _legacy_dict(state: Any) -> dict[str, Any]:
        """Attribute dict of a decoded legacy `Recording` (or the decoded
        dict itself for very old states)."""
        if isinstance(state, dict):
            return state
        return {
            "_time_barked": getattr(state, "_time_barked", {}),
            "_start_end": getattr(state, "_start_end", []),
            "_activity_tracker": getattr(state, "_activity_tracker", []),
        }

    # ------------------------------------------------------------------ #
    # activities

    @property
    def activity_tracker(self) -> deque[Activity]:
        """Activities derived from activity events, newest first."""
        activities: deque[Activity] = deque()
        for event in reversed(self._store.events(kind=EVENT_KIND_ACTIVITY)):
            payload = event["payload"]
            activities.append(
                Activity(
                    label=payload.get("label", "Bark"),
                    date=event["timestamp"],
                    duration=timedelta(seconds=payload.get("seconds", 0)),
                    audio_path=Path(payload.get("audio_path", "")),
                )
            )
        return activities

    @property
    def last_label(self) -> Activity | None:
        """The most recent activity, or None when there is none.

        The tracker iterates newest first, so the first item is the
        latest activity---the same one the old `_last_label` field
        pointed at.
        """
        tracker = self.activity_tracker
        return tracker[0] if tracker else None

    def add_activity(self, activity: Activity) -> None:
        self._store.append(
            EVENT_KIND_ACTIVITY,
            {
                "seconds": int(activity.duration.total_seconds()),
                "label": activity.label,
                "audio_path": str(activity.audio_path),
                "uid": activity.uid,
            },
            timestamp=(
                activity.date if activity.date.tzinfo else activity.date.astimezone()
            ),
        )

    def clear_activity(self) -> None:
        # With an append-only store, clearing means migrating nothing
        # and reporting no activities: kept for API compatibility.
        pass

    def daily_activities_formated(self) -> str:
        activities = ""
        for activity in self.activity_tracker:
            if activity.date.date() == datetime.now().date():
                activities += (
                    activity.date.strftime("%H %M %S") + ": " + activity.label + "\n"
                )
        return activities

    def activities_formated(self) -> str:
        activities = ""
        for activity in self.activity_tracker:
            activities += activity.date.isoformat() + "---" + activity.label + "\n"
        return activities[:-1]

    # ------------------------------------------------------------------ #
    # time barked

    @property
    def all_time_barked(self) -> dict[str, timedelta]:
        """Barking time per local day (``%Y-%m-%d``)."""
        return self._store.days()

    @property
    def time_barked(self) -> timedelta:
        now = datetime.now().strftime("%Y-%m-%d")
        return self._store.days().get(now, timedelta(0))

    def add_time_barked(self, value: timedelta, day: str | None = None) -> None:
        if value.total_seconds() <= 0:
            return
        timestamp = datetime.now(tz=timezone.utc)
        if day is not None:
            try:
                parsed = datetime.strptime(day, "%Y-%m-%d")
            except ValueError:
                parsed = datetime.strptime(day, "%d-%m-%Y")
            timestamp = parsed.replace(hour=12).astimezone()
        self._store.append(
            EVENT_KIND_BARK,
            {"seconds": int(value.total_seconds())},
            timestamp=timestamp,
        )

    # ------------------------------------------------------------------ #
    # recording sessions

    @property
    def start_end(self) -> list[tuple[datetime, datetime | None]]:
        """Recording sessions derived from start/stop events."""
        sessions: list[tuple[datetime, datetime | None]] = []
        start: datetime | None = None
        for event in self._store.events():
            if event["kind"] == EVENT_KIND_RECORDING_START:
                start = event["timestamp"]
            elif event["kind"] == EVENT_KIND_RECORDING_STOP and start is not None:
                sessions.append((start, event["timestamp"]))
                start = None
        if start is not None:
            sessions.append((start, datetime.now(tz=timezone.utc)))
        return sessions

    @property
    def start(self) -> datetime | None:
        events = self._store.events(kind=EVENT_KIND_RECORDING_START)
        return events[-1]["timestamp"] if events else None

    @start.setter
    def start(self, value: datetime) -> None:
        self._store.append(
            EVENT_KIND_RECORDING_START,
            {},
            timestamp=value if value.tzinfo else value.astimezone(),
        )

    def end(self, value: datetime) -> None:
        assert self.start is not None
        self._store.append(
            EVENT_KIND_RECORDING_STOP,
            {},
            timestamp=value if value.tzinfo else value.astimezone(),
        )

    # ------------------------------------------------------------------ #
    # compatibility helpers

    def merge(self, recording: "Recording") -> None:
        """Merge another recording's events into this one.

        With the event store, merging is simply appending the events
        of the other state that this store is missing. Events are
        identified by content (kind, timestamp, payload), so repeated
        merges are no-ops---the old state-merging problems (data loss
        on union, duplicated activities) cannot happen anymore.
        """
        other = recording._store.export_bytes()

        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(other)
        remote = sqlite3.connect(tmp_path)
        try:
            remote.row_factory = sqlite3.Row
            rows = remote.execute("SELECT * FROM events ORDER BY id ASC").fetchall()
            known = {
                (e["timestamp"], e["kind"], e["payload"]) for e in self._store.events()
            }
            for row in rows:
                key = (row["timestamp"], row["kind"], row["payload"])
                if key in known:
                    continue
                ts = datetime.fromisoformat(row["timestamp"])
                payload = json.loads(row["payload"]) if row["payload"] else {}
                self._store.append(row["kind"], payload, timestamp=ts)
        finally:
            remote.close()
            tmp_path.unlink(missing_ok=True)

    def upload(self, sync_service: BaseSync) -> None:
        """Upload the event store database to the backup service.

        Nextcloud/Google Drive keep working unchanged: instead of the
        JSON state file they now store the SQLite database itself.
        The store syncs as one file, including a checkpointed copy of
        the WAL so the snapshot is complete.
        """
        sync_service.update_file(self._store.path)

    @property
    def output_folder(self) -> Path:
        return self._output_folder

    @output_folder.setter
    def output_folder(self, output_folder: Path) -> None:
        self._output_folder = Path(output_folder).absolute()
        self._store = EventStore(self._output_folder)

    @property
    def feed_data(self) -> dict[str, Any]:
        items = []
        for activity in self.activity_tracker:
            items.append(activity.to_rss_feed_item())
        return {
            "title": "Bark monitor",
            "link": "http://www.bark.malcolmmielle.phd/",
            "description": "Is watson barking.",
            "language": "en-us",
            "generator": "Bark Monitor Watson",
            "last_build_date": datetime.now(),
            "category": [
                Category(content="1765", attrs=CategoryAttrs(domain="Syndic8"))
            ],
            "managing_editor": "barkmonitor@example.com",
            "ttl": 1,
            "item": items,
        }
