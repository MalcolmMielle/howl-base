import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from bark_monitor.storage.event_store import (
    EVENT_KIND_ACTIVITY,
    EVENT_KIND_BARK,
    EVENT_KIND_RECORDING_START,
    EVENT_KIND_RECORDING_STOP,
    GENESIS_HASH,
    EventStore,
)


class TestEventStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.store = EventStore(self.folder)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_append_and_read_back(self) -> None:
        ts = datetime(2024, 6, 25, 18, 54, tzinfo=timezone.utc)
        self.store.append(
            EVENT_KIND_BARK, {"seconds": 2, "label": "Bark"}, timestamp=ts
        )
        events = self.store.events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["kind"], EVENT_KIND_BARK)
        self.assertEqual(events[0]["timestamp"], ts)
        self.assertEqual(events[0]["payload"]["seconds"], 2)
        self.assertNotEqual(events[0]["hash"], GENESIS_HASH)
        self.assertEqual(events[0]["prev_hash"], GENESIS_HASH)

    def test_naive_timestamp_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.store.append(
                EVENT_KIND_BARK, {"seconds": 1}, timestamp=datetime(2024, 1, 1)
            )

    def test_day_aggregation(self) -> None:
        # Two barks on the same local day sum up.
        ts1 = datetime(2024, 6, 25, 10, 0, tzinfo=timezone.utc)
        ts2 = datetime(2024, 6, 25, 15, 0, tzinfo=timezone.utc)
        self.store.append(EVENT_KIND_BARK, {"seconds": 30}, timestamp=ts1)
        self.store.append(EVENT_KIND_BARK, {"seconds": 15}, timestamp=ts2)
        days = self.store.days()
        self.assertEqual(len(days), 1)
        self.assertEqual(list(days.values())[0], timedelta(seconds=45))

    def test_activity_events_do_not_count_in_days(self) -> None:
        # The old code double-counted: add_activity AND add_time_barked
        # both grew the day total. Activity events must only feed the
        # activity tracker, bark events the day totals.
        ts = datetime(2024, 6, 25, 10, 0, tzinfo=timezone.utc)
        self.store.append(
            EVENT_KIND_ACTIVITY,
            {"seconds": 30, "label": "Bark"},
            timestamp=ts,
        )
        self.assertEqual(self.store.days(), {})
        self.assertEqual(len(self.store.events(kind=EVENT_KIND_ACTIVITY)), 1)

    def test_chain_links_each_event(self) -> None:
        ts1 = datetime(2024, 6, 25, 10, 0, tzinfo=timezone.utc)
        ts2 = datetime(2024, 6, 25, 10, 1, tzinfo=timezone.utc)
        e1 = self.store.append(EVENT_KIND_BARK, {"seconds": 1}, timestamp=ts1)
        e2 = self.store.append(EVENT_KIND_BARK, {"seconds": 2}, timestamp=ts2)
        events = self.store.events()
        self.assertEqual(events[0]["prev_hash"], GENESIS_HASH)
        self.assertEqual(events[1]["prev_hash"], events[0]["hash"])
        self.assertEqual(e1, 1)
        self.assertEqual(e2, 2)

    def test_verify_chain_ok(self) -> None:
        ts = datetime(2024, 6, 25, 10, 0, tzinfo=timezone.utc)
        for i in range(5):
            self.store.append(
                EVENT_KIND_BARK, {"seconds": i, "n": i}, timestamp=ts
            )
        self.assertTrue(self.store.verify_chain())

    def test_verify_chain_detects_tampering(self) -> None:
        ts = datetime(2024, 6, 25, 10, 0, tzinfo=timezone.utc)
        for i in range(5):
            self.store.append(
                EVENT_KIND_BARK, {"seconds": i, "n": i}, timestamp=ts
            )
        # Retroactively edit the payload of event 2 (SQL bypasses the
        # append-only discipline; an attacker would do the same).
        with sqlite3.connect(self.store.path) as connection:
            connection.execute(
                "UPDATE events SET payload = '{\"seconds\":999,\"n\":2}' WHERE id = 2"
            )
        self.assertFalse(self.store.verify_chain())

    def test_verify_chain_detects_deletion(self) -> None:
        ts = datetime(2024, 6, 25, 10, 0, tzinfo=timezone.utc)
        for i in range(5):
            self.store.append(
                EVENT_KIND_BARK, {"seconds": i, "n": i}, timestamp=ts
            )
        with sqlite3.connect(self.store.path) as connection:
            connection.execute("DELETE FROM events WHERE id = 3")
        self.assertFalse(self.store.verify_chain())

    def test_export_bytes_roundtrip(self) -> None:
        ts = datetime(2024, 6, 25, 10, 0, tzinfo=timezone.utc)
        self.store.append(EVENT_KIND_BARK, {"seconds": 7}, timestamp=ts)
        self.store.append(
            EVENT_KIND_ACTIVITY,
            {"seconds": 7, "label": "Bark"},
            timestamp=ts,
        )

        data = self.store.export_bytes()
        self.assertTrue(data[:16].startswith(b"SQLite format 3"))

        # A store opened from the snapshot must verify and read the
        # same history.
        with TemporaryDirectory() as other:
            other_path = Path(other) / "snapshot.db"
            other_path.write_bytes(data)
            restored = sqlite3.connect(other_path)
            rows = restored.execute("SELECT COUNT(*) FROM events").fetchone()
            self.assertEqual(rows[0], 2)
            restored.close()

    def test_wal_reader_during_write(self) -> None:
        # A second connection must see committed appends immediately:
        # the API/bot threads read while the recorder appends.
        ts = datetime(2024, 6, 25, 10, 0, tzinfo=timezone.utc)
        for i in range(3):
            self.store.append(
                EVENT_KIND_BARK, {"seconds": i, "n": i}, timestamp=ts
            )
        # new store object = new connections, like another thread
        other = EventStore(self.folder)
        self.assertEqual(len(other.events()), 3)
        self.assertTrue(other.verify_chain())

    def test_schema_version(self) -> None:
        with sqlite3.connect(self.store.path) as connection:
            version = connection.execute(
                "SELECT value FROM schema_info WHERE key = 'version'"
            ).fetchone()
        self.assertEqual(int(version[0]), 1)

    def test_future_schema_rejected(self) -> None:
        with sqlite3.connect(self.store.path) as connection:
            connection.execute(
                "UPDATE schema_info SET value = '99' WHERE key = 'version'"
            )
        with self.assertRaises(RuntimeError):
            EventStore(self.folder)

    def test_recording_sessions(self) -> None:
        start = datetime(2024, 6, 25, 9, 0, tzinfo=timezone.utc)
        stop = datetime(2024, 6, 25, 9, 30, tzinfo=timezone.utc)
        self.store.append(EVENT_KIND_RECORDING_START, {}, timestamp=start)
        self.store.append(EVENT_KIND_RECORDING_STOP, {}, timestamp=stop)
        kinds = [e["kind"] for e in self.store.events()]
        self.assertEqual(
            kinds, [EVENT_KIND_RECORDING_START, EVENT_KIND_RECORDING_STOP]
        )


if __name__ == "__main__":
    unittest.main()
