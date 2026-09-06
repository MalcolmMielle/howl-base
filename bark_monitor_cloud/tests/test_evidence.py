"""Evidence PDFs: the endpoint, the meter, and the chain-derived numbers.

Covers the ``/api/evidence`` route end to end - auth and ownership checks,
the per-month PDF meter (free tier stops at its limit, pro goes higher),
and that every number in a report is derived from the verified events
(bark seconds per day, the 7-day total, the event count, the chain
verdict) rather than stored by the app.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud.chain import GENESIS_HASH, canonical_payload, hash_event
from bark_monitor_cloud import evidence_router
from bark_monitor_cloud.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    # Fresh DB per test; fixed secret so tokens verify across calls.
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
    os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "0"
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    return TestClient(create_app(str(tmp_path / "test.db")))


def _auth_headers(c: TestClient, email: str = "user@example.com") -> dict:
    c.post("/auth/magic", json={"email": email})
    connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        "SELECT token FROM magic_links ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    connection.close()
    resp = c.get("/auth/verify", params={"token": row["token"]})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def _pair(c: TestClient, email: str = "user@example.com") -> dict:
    headers = _auth_headers(c, email)
    created = c.post(
        "/devices", json={"name": "Living room", "location": "Hallway"},
        headers=headers,
    )
    assert created.status_code == 201
    device = created.json()
    pair = c.post(
        "/devices/pair",
        json={"pairing_code": device["pairing_code"], "device_uid": f"uid-{email}"}
    )
    assert pair.status_code == 200
    return {
        "device": device,
        "device_token": pair.json()["device_token"],
        "headers": headers,
    }


def _activity_payload(seconds: int, label: str) -> dict:
    """The decoded activity payload a device sends (day key is not carried)."""
    return {"seconds": seconds, "label": label, "audio_path": "", "uid": f"uid-{label}"}


def _make_events() -> tuple[list[dict], str]:
    """Three chained events (two barks then one activity) and the activity hash.

    The bark on 06-02 is the last bark before the activity, so the episode's
    device-local day resolves to 06-02.
    """
    bark1 = _bark_event("2025-06-01", 5, GENESIS_HASH)
    bark2 = _bark_event("2025-06-02", 10, bark1["hash"])
    activity = _activity_event("2025-06-02", 12, "Doorbell", bark2["hash"])
    events = [bark1, bark2, activity]
    for i, ev in enumerate(events, start=1):
        ev["id"] = i
    return events, activity["hash"]


def _bark_event(day: str, seconds: int, prev_hash: str) -> dict:
    ts = f"{day}T10:00:00+00:00"
    payload = canonical_payload({"seconds": seconds, "day": day})
    hash_ = hash_event(ts, "bark", payload, prev_hash)
    return {
        "timestamp": ts, "kind": "bark",
        "payload": {"seconds": seconds, "day": day},
        "prev_hash": prev_hash, "hash": hash_,
    }


def _activity_event(day: str, seconds: int, label: str, prev_hash: str) -> dict:
    ts = f"{day}T18:00:00+00:00"
    payload = canonical_payload(_activity_payload(seconds, label))
    hash_ = hash_event(ts, "activity", payload, prev_hash)
    return {
        "timestamp": ts, "kind": "activity",
        "payload": _activity_payload(seconds, label),
        "prev_hash": prev_hash, "hash": hash_,
    }


def _push(c: TestClient, token_headers: dict, events: list[dict]) -> None:
    resp = c.post(
        "/ingest/push",
        json={"events": events, "last_device_event_id": len(events)},
        headers=token_headers,
    )
    assert resp.status_code == 200, resp.json()


def _upgrade_to_pro(c: TestClient, headers: dict) -> None:
    """Fake checkout + pay: flips the user to the 40-PDF pro tier."""
    checkout = c.post("/billing/checkout", headers=headers).json()
    c.post(checkout["checkout_url"])


# --------------------------------------------------------------------------- #
# Endpoint behaviour
# --------------------------------------------------------------------------- #


class TestEvidenceEndpoint:
    def test_report_is_a_valid_pdf(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        events, activity_hash = _make_events()
        _push(client, token_headers, events)

        resp = client.get(
            f"/api/evidence/{pair['device']['id']}/{activity_hash}",
            headers=pair["headers"],
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/pdf")
        assert resp.content.startswith(b"%PDF")
        assert len(resp.content) > 1000  # a real, multi-section document

    def test_activities_endpoint_exposes_hash_and_device(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        events, activity_hash = _make_events()
        _push(client, token_headers, events)

        feed = client.get(
            "/api/activities",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        activities = [a for a in feed if a["hash"] == activity_hash]
        assert len(activities) == 1
        episode = activities[0]
        assert episode["device_id"] == pair["device"]["id"]
        assert episode["label"] == "Doorbell"

    def test_report_rejects_without_auth(self, client: TestClient) -> None:
        pair = _pair(client)
        events, activity_hash = _make_events()
        _push(client, {"Authorization": f"Bearer {pair['device_token']}"}, events)

        resp = client.get(f"/api/evidence/{pair['device']['id']}/{activity_hash}")
        assert resp.status_code == 401

    def test_report_is_404_for_unknown_episode(self, client: TestClient) -> None:
        pair = _pair(client)
        events, _ = _make_events()
        _push(client, {"Authorization": f"Bearer {pair['device_token']}"}, events)

        resp = client.get(
            f"/api/evidence/{pair['device']['id']}/{'0' * 64}",
            headers=pair["headers"],
        )
        assert resp.status_code == 404

    def test_report_is_404_for_another_users_device(self, client: TestClient) -> None:
        owner = _pair(client, "owner@example.com")
        intruder = _auth_headers(client, "intruder@example.com")
        events, activity_hash = _make_events()
        _push(
            client, {"Authorization": f"Bearer {owner['device_token']}"}, events
        )

        resp = client.get(
            f"/api/evidence/{owner['device']['id']}/{activity_hash}",
            headers=intruder,
        )
        assert resp.status_code == 404


# --------------------------------------------------------------------------- #
# Metering
# --------------------------------------------------------------------------- #


class TestMeter:
    def test_free_tier_stops_at_its_limit(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        events, activity_hash = _make_events()
        _push(client, token_headers, events)

        # Usage starts at zero and the badge on /api/me agrees.
        assert client.get("/api/me", headers=pair["headers"]).json()[
            "pdfs_used_this_month"
        ] == 0

        first = client.get(
            f"/api/evidence/{pair['device']['id']}/{activity_hash}",
            headers=pair["headers"],
        )
        assert first.status_code == 200

        # Free tier allows one evidence PDF per month.
        second = client.get(
            f"/api/evidence/{pair['device']['id']}/{activity_hash}",
            headers=pair["headers"],
        )
        assert second.status_code == 403

    def test_pro_tier_much_higher_limit(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        events, activity_hash = _make_events()
        _push(client, token_headers, events)

        _upgrade_to_pro(client, pair["headers"])

        used = 0
        for _ in range(3):
            resp = client.get(
                f"/api/evidence/{pair['device']['id']}/{activity_hash}",
                headers=pair["headers"],
            )
            assert resp.status_code == 200
            assert resp.content.startswith(b"%PDF")
            used += 1

        assert client.get("/api/me", headers=pair["headers"]).json()[
            "pdfs_used_this_month"
        ] == used

    def test_meter_is_per_user(self, client: TestClient) -> None:
        a_pair = _pair(client, "a@example.com")
        b_pair = _pair(client, "b@example.com")
        a_token = {"Authorization": f"Bearer {a_pair['device_token']}"}
        b_token = {"Authorization": f"Bearer {b_pair['device_token']}"}

        events_a, hash_a = _make_events()
        _push(client, a_token, events_a)

        # A consumes its one free PDF...
        assert client.get(
            f"/api/evidence/{a_pair['device']['id']}/{hash_a}",
            headers=a_pair["headers"],
        ).status_code == 200

        # ...B still has its own allowance on its own device.
        events_b, hash_b = _make_events()
        _push(client, b_token, events_b)
        assert client.get(
            f"/api/evidence/{b_pair['device']['id']}/{hash_b}",
            headers=b_pair["headers"],
        ).status_code == 200


# --------------------------------------------------------------------------- #
# The numbers are derived from the chain
# --------------------------------------------------------------------------- #


class TestDerivedNumbers:
    def _row(self, connection: sqlite3.Connection, table: str, **where) -> dict | None:
        clauses = " AND ".join(f"{k} = ?" for k in where)
        params = tuple(where.values())
        query = f"SELECT * FROM {table}"
        if clauses:
            query += f" WHERE {clauses}"
        row = connection.execute(query, params).fetchone()
        return dict(row) if row else None

    def test_report_numbers_are_derived(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        events, activity_hash = _make_events()
        _push(client, token_headers, events)

        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.row_factory = sqlite3.Row
        device = self._row(connection, "devices", id=pair["device"]["id"])
        episode = self._row(connection, "events", hash=activity_hash)

        report = evidence_router._report_for(connection, dict(device), dict(episode))

        assert report.total_events == 3  # 2 barks + 1 activity
        # 06-02 is the episode's day and carries the second bark's 10s.
        assert report.day_seconds == 10
        # 7 days ending 06-02: 5 (06-01) + 10 (06-02).
        assert report.week_seconds == 15
        assert report.chain_verified is True
        assert report.event_hash == activity_hash
        assert report.audio_available is False
        connection.close()

    def test_chain_verdict_reflects_tampering(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        events, activity_hash = _make_events()
        _push(client, token_headers, events)

        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.row_factory = sqlite3.Row
        # Tamper an earlier bark: the chain no longer verifies from head.
        connection.execute(
            "UPDATE events SET payload = ? WHERE kind = 'bark' AND id < ?",
            (canonical_payload({"seconds": 999, "day": "2025-06-01"}), activity_hash),
        )
        connection.commit()
        episode = self._row(connection, "events", hash=activity_hash)
        report = evidence_router._report_for(
            connection, dict(pair["device"]), dict(episode)
        )
        connection.close()

        assert report.chain_verified is False


class TestHelpers:
    def test_day_of_episode_is_last_preceding_bark(self) -> None:
        events, _ = _make_events()
        # The router reads the stored, canonical JSON-string payload.
        stored = [
            {**ev, "payload": canonical_payload(ev["payload"])} for ev in events
        ]
        activity = next(e for e in stored if e["kind"] == "activity")
        assert evidence_router._day_of_episode(stored, activity["id"]) == "2025-06-02"

    def test_week_total_winsows_back_seven_days(self) -> None:
        day_totals = {"2025-06-01": 5, "2025-06-02": 10, "2025-05-01": 42}
        # 05-01 is outside the 7-day window ending 06-02, so it is excluded.
        assert evidence_router._week_total(day_totals, "2025-06-02") == 15

    def test_week_total_unknown_day_is_all_recorded(self) -> None:
        assert evidence_router._week_total({"2025-06-02": 10}, None) == 10

    def test_format_seconds_helper(self) -> None:
        from bark_monitor_cloud.pdf import _format_seconds as fmt

        assert fmt(0) == "0s"
        assert fmt(45) == "45s"
        assert fmt(65) == "1m 05s"

    def test_build_pdf_is_stable(self) -> None:
        from bark_monitor_cloud.pdf import build_evidence_pdf, EvidenceReport

        report = EvidenceReport(
            device_name="Living room",
            device_location="Hallway",
            label="Doorbell",
            duration_seconds=12,
            occurred_at=datetime(2025, 6, 2, 18, 0, tzinfo=timezone.utc),
            event_hash="a" * 64,
            prev_hash="b" * 64,
            head_hash="c" * 64,
            chain_verified=True,
            anchor_hash=GENESIS_HASH,
            total_events=3,
            day_seconds=10,
            week_seconds=15,
            audio_url="/api/audio/1/" + "a" * 64,
            audio_available=True,
            report_created_at=datetime(2025, 6, 5, 9, 0, tzinfo=timezone.utc),
        )
        pdf = build_evidence_pdf(report)
        assert pdf.startswith(b"%PDF")
