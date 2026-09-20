"""Retention pruning tests: chain stays verifiable after pruning.

Covers: free users' events pruned to the window, the retained chain
verifies from the anchor (anchored_verify_chain), day totals reflect
only retained events, the owner keeps everything, re-pushing a full
chain after prune succeeds (suffix verification), and the settings
kill-switch (free_tier_retention_days=0 disables).
"""

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud import chain
from bark_monitor_cloud.main import create_app
from bark_monitor_cloud.retention import prune_device_events, prune_user


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
    os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "7"
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    app = create_app(str(tmp_path / "test.db"))
    return TestClient(app)


def _auth_headers(client: TestClient, email: str = "user@example.com") -> dict:
    client.post("/auth/magic", json={"email": email})
    connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        "SELECT token FROM magic_links ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    connection.close()
    response = client.get("/auth/verify", params={"token": row["token"]})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _pair(client: TestClient, email: str = "user@example.com") -> dict:
    headers = _auth_headers(client, email)
    response = client.post("/devices", json={"name": "Living room"}, headers=headers)
    assert response.status_code == 201
    device = response.json()
    pair = client.post(
        "/devices/pair",
        json={"pairing_code": device["pairing_code"], "device_uid": "uid-123"},
    )
    assert pair.status_code == 200
    return {
        "device": device,
        "device_token": pair.json()["device_token"],
        "headers": headers,
    }


def _chain_events(n: int, days_back_first: int) -> list[dict]:
    """A valid bark chain of n events, one per day, oldest first.

    ``days_back_first`` is the age of the first event in days.
    """
    events = []
    prev = chain.GENESIS_HASH
    now = datetime.now(tz=timezone.utc)
    for i in range(n):
        when = now - timedelta(days=days_back_first - i)
        timestamp = when.strftime("%Y-%m-%dT%H:%M:%S+00:00")
        day = when.strftime("%Y-%m-%d")
        payload = chain.canonical_payload({"seconds": 10, "day": day})
        hash_ = chain.hash_event(timestamp, "bark", payload, prev)
        events.append(
            {
                "timestamp": timestamp,
                "kind": "bark",
                "payload": {"seconds": 10, "day": day},
                "prev_hash": prev,
                "hash": hash_,
            }
        )
        prev = hash_
    return events


def _push(client: TestClient, pair: dict, events: list[dict]) -> dict:
    response = client.post(
        "/ingest/push",
        json={
            "events": events,
            "last_device_event_id": len(events),
        },
        headers={"Authorization": f"Bearer {pair['device_token']}"},
    )
    assert response.status_code == 200
    return response.json()


class TestRetentionPrune:
    def test_push_prunes_old_events_free_tier(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        events = _chain_events(30, 29)  # oldest is 29 days old
        result = _push(client, pair, events)
        assert result["accepted"] == 30

        # Only the last 7 days survive (+today).
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        count = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        connection.close()
        assert count == 7

        # ...and the retained chain still verifies (via the anchor).
        integrity = client.get(
            "/api/integrity",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        assert integrity["verified"] is True
        assert integrity["event_count"] == 7

    def test_day_totals_reflect_retained_window(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        _push(client, pair, _chain_events(30, 29))
        days = client.get(
            "/api/days",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        assert len(days) == 7

    def test_owner_keeps_history(self, client: TestClient) -> None:
        """Owner = unlimited: nothing pruned inside 30 days of data."""
        pair = _pair(client)
        # The operator role is set directly in the database.
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.execute(
            "UPDATE users SET role = 'owner' WHERE email = 'user@example.com'"
        )
        connection.commit()
        connection.close()

        _push(client, pair, _chain_events(30, 29))
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        count = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        connection.close()
        assert count == 30

    def test_repush_full_chain_after_prune(
        self, client: TestClient
    ) -> None:
        """Device re-pushes its full local chain (at-least-once): the
        pruned prefix must not break verification — the suffix that
        extends the head is accepted, the rest is skipped."""
        pair = _pair(client)
        events = _chain_events(30, 29)
        _push(client, pair, events)
        result = _push(client, pair, events)  # exact same batch
        # Nothing new; the 7 still-retained events come back as
        # duplicates (the pre-2c re-delivery contract), the 23
        # pruned ones are skipped.
        assert result["accepted"] == 0
        assert result["duplicate"] == 7

        # A batch extending the head with new events still works:
        # build genuinely new events chained from the current head.
        prev = events[-1]["hash"]
        now = datetime.now(tz=timezone.utc)
        new_events = []
        for i in range(2):
            timestamp = (
                now + timedelta(minutes=i + 1)
            ).strftime("%Y-%m-%dT%H:%M:%S+00:00")
            payload = chain.canonical_payload(
                {"seconds": 3, "day": now.strftime("%Y-%m-%d")}
            )
            hash_ = chain.hash_event(timestamp, "bark", payload, prev)
            new_events.append(
                {
                    "timestamp": timestamp,
                    "kind": "bark",
                    "payload": {"seconds": 3, "day": now.strftime("%Y-%m-%d")},
                    "prev_hash": prev,
                    "hash": hash_,
                }
            )
            prev = hash_
        # Push the full old batch PLUS the new events, like the
        # device does when its ack was lost.
        result = _push(client, pair, events + new_events)
        assert result["accepted"] == 2
        integrity = client.get(
            "/api/integrity",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        assert integrity["verified"] is True

    def test_prune_writes_anchor(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        _push(client, pair, _chain_events(30, 29))
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.row_factory = sqlite3.Row
        anchor_row = connection.execute(
            "SELECT anchor_hash FROM chain_anchors WHERE device_id = ?",
            (pair["device"]["id"],),
        ).fetchone()
        first_surviving = connection.execute(
            "SELECT prev_hash FROM events ORDER BY id ASC LIMIT 1"
        ).fetchone()
        connection.close()
        assert anchor_row is not None
        # The anchor is what the first surviving event chains from.
        assert anchor_row["anchor_hash"] == first_surviving["prev_hash"]


class TestKillSwitch:
    def test_zero_days_disables_pruning(self, tmp_path: Path) -> None:
        """free_tier_retention_days=0 (the default) = keep everything."""
        os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
        os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "0"
        db_path = str(tmp_path / "test.db")
        os.environ["BARK_CLOUD_DATABASE_PATH"] = db_path
        from bark_monitor_cloud import config

        config.get_settings.cache_clear()
        app = create_app(db_path)
        client = TestClient(app)

        pair = _pair(client)
        _push(client, pair, _chain_events(30, 29))
        connection = sqlite3.connect(db_path)
        count = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        connection.close()
        assert count == 30


class TestPruneUnit:
    def test_prune_device_events_returns_count(
        self, tmp_path: Path
    ) -> None:
        """Unit-level: prune_device_events deletes and reports."""
        os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
        os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "7"
        os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
        from bark_monitor_cloud import config

        config.get_settings.cache_clear()
        app = create_app(str(tmp_path / "test.db"))
        connection = app.state.db

        connection.execute(
            "INSERT INTO users (email, tier, created_at)"
            " VALUES ('u@x.y', 'free', '2025-01-01T00:00:00+00:00')"
        )
        user_id = connection.execute(
            "SELECT id FROM users"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO devices (user_id, name, device_token, created_at)"
            " VALUES (?, 'd', 'tok', '2025-01-01T00:00:00+00:00')",
            (user_id,),
        )
        device_id = connection.execute("SELECT id FROM devices").fetchone()[0]

        cutoff = "2025-06-01T00:00:00+00:00"
        for i in range(5):
            when = f"2025-05-{i + 1:02d}T10:00:00+00:00"
            connection.execute(
                "INSERT INTO events (device_id, timestamp, kind, payload,"
                " prev_hash, hash) VALUES (?, ?, 'bark', '{}', 'p', 'h')",
                (device_id, when),
            )
        connection.commit()

        deleted = prune_device_events(connection, device_id, cutoff)
        assert deleted == 5
        # Second prune is a no-op.
        assert prune_device_events(connection, device_id, cutoff) == 0

    def test_prune_user_uses_role_window(
        self, tmp_path: Path
    ) -> None:
        """prune_user derives the cutoff from the user's role."""
        os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
        os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "7"
        os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
        from bark_monitor_cloud import config

        config.get_settings.cache_clear()
        app = create_app(str(tmp_path / "test.db"))
        connection = app.state.db

        connection.execute(
            "INSERT INTO users (email, tier, created_at)"
            " VALUES ('u@x.y', 'free', '2025-01-01T00:00:00+00:00')"
        )
        user = connection.execute("SELECT * FROM users").fetchone()
        deleted = prune_user(connection, dict(user))
        assert deleted == 0  # no devices, nothing to prune
