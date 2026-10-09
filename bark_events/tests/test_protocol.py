"""Golden-vector tests pinning the event protocol forever.

These hashes were computed with the original bark_monitor algorithm
(Phase 1, 2025). If one of these tests fails, you are about to
invalidate every hash chain ever recorded on every user device.
Do not "fix" the test. Do not change the algorithm casually.

The only legitimate reason to touch this file: a deliberate,
documented protocol break with a migration path for existing
recording.db files.
"""

import unittest

from bark_events import (
    GENESIS_HASH,
    DeviceState,
    canonical_payload,
    day_totals_from_events,
    device_state,
    hash_event,
    verify_chain,
    verify_segment,
)


class TestProtocol(unittest.TestCase):
    def test_canonical_payload_encoding(self) -> None:
        # Deterministic: key order must not matter.
        self.assertEqual(
            canonical_payload({"seconds": 42, "day": "2025-06-01"}),
            '{"day":"2025-06-01","seconds":42}',
        )

    def test_hash_golden_vectors(self) -> None:
        # Computed with the Phase 1 algorithm. DO NOT UPDATE.
        payload1 = canonical_payload({"seconds": 42, "day": "2025-06-01"})
        hash1 = hash_event(
            "2025-06-01T10:00:00+00:00", "bark", payload1, GENESIS_HASH
        )
        self.assertEqual(
            hash1,
            "3afba82f9cd332342e87317ff0dbe57c5c044d7d50d1db681eedcd81a05b5ec3",
        )

        payload2 = canonical_payload(
            {"seconds": 7, "label": "Bark", "day": "2025-06-02"}
        )
        hash2 = hash_event(
            "2025-06-02T08:30:00+02:00", "activity", payload2, hash1
        )
        self.assertEqual(
            hash2,
            "e71f833d6d9b5ec91f48b78c328ed2f9d15fd6956ae4b704a878b76f85c859a2",
        )

    def test_verify_chain(self) -> None:
        payload = canonical_payload({"seconds": 1})
        h1 = hash_event("2025-06-01T10:00:00+00:00", "bark", payload, GENESIS_HASH)
        h2 = hash_event("2025-06-01T10:01:00+00:00", "bark", payload, h1)
        events = [
            {
                "timestamp": "2025-06-01T10:00:00+00:00",
                "kind": "bark",
                "payload": payload,
                "prev_hash": GENESIS_HASH,
                "hash": h1,
            },
            {
                "timestamp": "2025-06-01T10:01:00+00:00",
                "kind": "bark",
                "payload": payload,
                "prev_hash": h1,
                "hash": h2,
            },
        ]
        self.assertTrue(verify_chain(events))
        # Tamper with one event: chain must stop verifying.
        tampered = [dict(events[0]), dict(events[1])]
        tampered[1]["prev_hash"] = GENESIS_HASH
        self.assertFalse(verify_chain(tampered))
        # Empty chain is trivially valid.
        self.assertTrue(verify_chain([]))

    def test_verify_segment_appends(self) -> None:
        payload = canonical_payload({"seconds": 1})
        h1 = hash_event("2025-06-01T10:00:00+00:00", "bark", payload, GENESIS_HASH)
        head = verify_segment(
            [
                {
                    "timestamp": "2025-06-01T10:00:00+00:00",
                    "kind": "bark",
                    "payload": payload,
                    "prev_hash": GENESIS_HASH,
                    "hash": h1,
                }
            ],
            GENESIS_HASH,
        )
        self.assertEqual(head, h1)
        # Empty segment: returns the expected prev.
        self.assertEqual(verify_segment([], h1), h1)

    def test_day_totals_from_events(self) -> None:
        def event(day: str, seconds: int, kind: str = "bark") -> dict:
            payload = canonical_payload({"seconds": seconds, "day": day})
            return {
                "timestamp": "2025-06-01T10:00:00+00:00",
                "kind": kind,
                "payload": payload,
                "prev_hash": GENESIS_HASH,
                "hash": "0" * 64,
            }

        events = [
            event("2025-06-01", 30),
            event("2025-06-01", 15),  # same day sums
            event("2025-06-02", 60),
            event("2025-06-02", 20, kind="activity"),  # never counts
            event(None, 5),  # legacy no-day event skipped
        ]
        # The None-day event cannot carry day: None in JSON. Build it
        # explicitly to test the legacy skip.
        legacy = {
            "timestamp": "2025-06-03T10:00:00+00:00",
            "kind": "bark",
            "payload": canonical_payload({"seconds": 5}),
            "prev_hash": GENESIS_HASH,
            "hash": "0" * 64,
        }
        events[-1] = legacy
        totals = day_totals_from_events(events)
        self.assertEqual(
            totals, {"2025-06-01": 45, "2025-06-02": 60}
        )


class TestDeviceState(unittest.TestCase):
    """The merged device state: the recorder states a device reports
    plus the two the cloud derives. The wire strings are pinned
    exactly like the event kinds above — a change here breaks the
    device-cloud protocol and the dashboard's TS type."""

    def test_wire_values_pinned(self) -> None:
        self.assertEqual(
            [state.value for state in DeviceState],
            ["recording", "paused", "stopped", "offline", "unknown"],
        )

    def test_members_are_their_wire_strings(self) -> None:
        # StrEnum: a member serializes (str(), json, requests params)
        # as its value, and compares equal to the plain string.
        self.assertEqual(str(DeviceState.PAUSED), "paused")
        self.assertEqual(DeviceState.RECORDING, "recording")

    def test_parse_roundtrip(self) -> None:
        self.assertIs(device_state("stopped"), DeviceState.STOPPED)
        self.assertIs(device_state("offline"), DeviceState.OFFLINE)

    def test_missing_or_garbage_degrades_to_unknown(self) -> None:
        # A state this server does not know yet (or a legacy recorder
        # that sends none) maps to UNKNOWN, never to a failure.
        self.assertIs(device_state("exploded"), DeviceState.UNKNOWN)
        self.assertIs(device_state(None), DeviceState.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
