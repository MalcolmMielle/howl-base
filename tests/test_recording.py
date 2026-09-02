import jsonpickle
import unittest
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from bark_monitor.fake_sync import FakeSync
from bark_monitor.recorders.recording import Activity, Recording

# Legacy recording.json state: deque tracker stored newest first
# (2023-01-02 before 2023-01-01), with `_last_label` on the newest.
LEGACY_STATE = jsonpickle.encode(
    {
        "_time_barked": {},
        "_start_end": [],
        "_activity_tracker": deque(
            [
                Activity(
                    label="test activity",
                    date=datetime(2023, 1, 2, tzinfo=timezone.utc),
                    duration=timedelta(seconds=0),
                    audio_path=Path(""),
                ),
                Activity(
                    label="test activity",
                    date=datetime(2023, 1, 1, tzinfo=timezone.utc),
                    duration=timedelta(seconds=0),
                    audio_path=Path(""),
                ),
            ]
        ),
    },
    keys=True,
)


class TestRecording(unittest.TestCase):
    def setUp(self) -> None:
        # tests/data contains the legacy recording.json used by the
        # migration tests.
        self.sync = FakeSync()

    def test_migrates_legacy_days(self) -> None:
        recording = Recording.read(Path("tests/data"), sync_service=self.sync)
        days = recording.all_time_barked
        # The legacy state has {"today": 2 days}. The legacy day key
        # "today" is not a calendar date, but the barking time must
        # still be carried over into the day aggregates.
        total = sum(t.total_seconds() for t in days.values())
        self.assertEqual(total, timedelta(2).total_seconds())

    def test_migrates_legacy_start_end(self) -> None:
        recording = Recording.read(Path("tests/data"), sync_service=self.sync)
        start_end = recording.start_end
        self.assertEqual(len(start_end), 1)
        self.assertEqual(start_end[0][0].year, 2023)
        self.assertEqual(start_end[0][0].month, 6)
        self.assertEqual(start_end[0][0].day, 25)

    def test_migrates_legacy_activities_order(self) -> None:
        # The legacy deque stored activities newest first (appendleft)
        # and `_last_label` pointed at the newest. After migration the
        # tracker must still report the newest as `last_label`.
        recording = Recording.read(Path("tests/data"), sync_service=self.sync)
        self.assertEqual(len(recording.activity_tracker), 2)
        newest = max(recording.activity_tracker, key=lambda a: a.date)
        self.assertEqual(recording.last_label.date, newest.date)

    def test_migration_is_idempotent(self) -> None:
        with TemporaryDirectory() as tmp:
            Recording.read(Path(tmp), sync_service=self.sync)
            with open(Path(tmp) / "recording.json", "w") as file:
                file.write(LEGACY_STATE)
            first = Recording.read(Path(tmp), sync_service=self.sync)
            second = Recording.read(Path(tmp), sync_service=self.sync)
            # The legacy file stays next to the database, so reads must
            # not re-migrate the same events every time.
            self.assertEqual(len(first.activity_tracker), 2)
            self.assertEqual(len(second.activity_tracker), 2)

    def test_last_label_is_the_latest_activity(self) -> None:
        with TemporaryDirectory() as tmp:
            recording = Recording.read(Path(tmp), sync_service=self.sync)
            oldest = Activity(
                label="oldest",
                date=datetime(2024, 1, 1, tzinfo=timezone.utc),
                duration=timedelta(seconds=1),
                audio_path=Path(""),
            )
            newest = Activity(
                label="newest",
                date=datetime(2024, 1, 2, tzinfo=timezone.utc),
                duration=timedelta(seconds=1),
                audio_path=Path(""),
            )
            recording.add_activity(oldest)
            recording.add_activity(newest)

            recording = Recording.read(Path(tmp), sync_service=self.sync)
            self.assertEqual(recording.last_label.label, "newest")

    def test_add_activity_and_time_barked_are_separate(self) -> None:
        with TemporaryDirectory() as tmp:
            recording = Recording.read(Path(tmp), sync_service=self.sync)
            before_days = sum(
                t.total_seconds() for t in recording.all_time_barked.values()
            )

            recording.add_time_barked(timedelta(seconds=10))
            recording.add_activity(
                Activity(
                    label="Bark",
                    date=datetime.now(tz=timezone.utc),
                    duration=timedelta(seconds=10),
                    audio_path=Path(""),
                )
            )

            recording = Recording.read(Path(tmp), sync_service=self.sync)
            after_days = sum(
                t.total_seconds() for t in recording.all_time_barked.values()
            )
            # Only the add_time_barked call grows the day total: the
            # activity must not double it.
            self.assertEqual(after_days - before_days, 10)
            self.assertEqual(len(recording.activity_tracker), 1)

    def test_merge_is_idempotent(self) -> None:
        with TemporaryDirectory() as tmp:
            recording = Recording.read(Path(tmp), sync_service=self.sync)
            remote = Recording.read(Path(tmp), sync_service=self.sync)

            recording.merge(remote)
            days_first = dict(recording.all_time_barked)
            activities_first = len(recording.activity_tracker)

            recording.merge(remote)
            self.assertEqual(recording.all_time_barked, days_first)
            self.assertEqual(len(recording.activity_tracker), activities_first)

    def test_start_end_sessions_from_events(self) -> None:
        with TemporaryDirectory() as tmp:
            recording = Recording.read(Path(tmp), sync_service=self.sync)
            self.assertEqual(recording.start_end, [])

            recording.start = datetime.now(tz=timezone.utc)
            recording.end(datetime.now(tz=timezone.utc))
            self.assertEqual(len(recording.start_end), 1)


if __name__ == "__main__":
    unittest.main()
