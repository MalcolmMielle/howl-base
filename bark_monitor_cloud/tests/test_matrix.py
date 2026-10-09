"""Matrix bot tests: registration, command queue, coalesced notifications.

The bot's Matrix layer (niobot) is thin wiring; everything here goes
through ``matrix_store`` against the real database, plus the API the
device talks to (``GET /devices/commands``) and the pairing-code
regeneration the register flow depends on.
"""

import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud import matrix_store
from bark_monitor_cloud.db import iso, utcnow
from bark_monitor_cloud.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
    os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "0"
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    app = create_app(str(tmp_path / "test.db"))
    return TestClient(app)


def _user_and_device(client: TestClient, email: str = "user@example.com") -> dict:
    """Sign in, create a device; returns auth headers and its pairing code."""
    client.post("/auth/magic", json={"email": email})
    connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        "SELECT token FROM magic_links ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    connection.close()
    response = client.get("/auth/verify", params={"token": row["token"]})
    assert response.status_code == 200
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    device = client.post("/devices", json={"name": "Living room"}, headers=headers)
    assert device.status_code == 201
    return {"headers": headers, "device": device.json()}


def _db() -> sqlite3.Connection:
    connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
    connection.row_factory = sqlite3.Row
    return connection


def _user_id(email: str = "user@example.com") -> int:
    connection = _db()
    row = connection.execute(
        "SELECT id FROM users WHERE email = ?", (email,)
    ).fetchone()
    assert row is not None
    return row["id"]


def _pair(client: TestClient, pairing_code: str) -> str:
    response = client.post(
        "/devices/pair",
        json={"pairing_code": pairing_code, "device_uid": "uid-123"},
    )
    assert response.status_code == 200
    return response.json()["device_token"]


def _push_bark_events(client: TestClient, token: str, count: int) -> None:
    """Push a verified chain of bark events for the paired device."""
    from bark_monitor_cloud.chain import (
        GENESIS_HASH,
        canonical_payload,
        hash_event,
    )

    prev = GENESIS_HASH
    events = []
    for i in range(count):
        timestamp = f"2026-09-18T1{i}:00:00+00:00"
        payload = canonical_payload({"seconds": 10, "day": "2026-09-18"})
        hash_ = hash_event(timestamp, "bark", payload, prev)
        events.append(
            {
                "timestamp": timestamp,
                "kind": "bark",
                "payload": {"seconds": 10, "day": "2026-09-18"},
                "prev_hash": prev,
                "hash": hash_,
            }
        )
        prev = hash_
    response = client.post(
        "/ingest/push",
        json={"events": events, "last_device_event_id": count},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["accepted"] == count


class TestRegister:
    def test_link_by_pairing_code(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        matrix_store.link_by_pairing_code(
            _db(), setup["device"]["pairing_code"], "@user:example.com", "!room:ex"
        )
        connection = _db()
        row = connection.execute(
            "SELECT * FROM users WHERE email = 'user@example.com'"
        ).fetchone()
        assert row["matrix_id"] == "@user:example.com"
        assert row["matrix_room_id"] == "!room:ex"

    def test_link_unknown_code_rejected(self, client: TestClient) -> None:
        _user_and_device(client)
        with pytest.raises(matrix_store.MatrixLinkError):
            matrix_store.link_by_pairing_code(
                _db(), "BOGUS", "@user:example.com", "!room:ex"
            )

    def test_registration_does_not_consume_code(self, client: TestClient) -> None:
        # The device still needs the code to pair after registering.
        setup = _user_and_device(client)
        matrix_store.link_by_pairing_code(
            _db(), setup["device"]["pairing_code"], "@user:example.com", "!room:ex"
        )
        _pair(client, setup["device"]["pairing_code"])  # asserts 200 internally

    def test_user_by_matrix_id(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        matrix_store.link_by_pairing_code(
            _db(), setup["device"]["pairing_code"], "@user:example.com", "!room:ex"
        )
        user = matrix_store.user_by_matrix_id(_db(), "@user:example.com")
        assert user is not None and user["email"] == "user@example.com"
        assert matrix_store.user_by_matrix_id(_db(), "@nobody:x") is None


class TestRegeneratePairingCode:
    def test_regenerate_allows_register_after_pairing(self, client: TestClient) -> None:
        # The common flow: the device already paired (code consumed),
        # the user links Matrix afterwards through a fresh code.
        setup = _user_and_device(client)
        _pair(client, setup["device"]["pairing_code"])

        response = client.post(
            f"/devices/{setup['device']['id']}/pairing-code", headers=setup["headers"]
        )
        assert response.status_code == 200
        new_code = response.json()["pairing_code"]
        assert new_code

        matrix_store.link_by_pairing_code(_db(), new_code, "@user:example.com", "!r:e")
        user = matrix_store.user_by_matrix_id(_db(), "@user:example.com")
        assert user is not None

    def test_regenerate_other_users_device_404(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        other = _user_and_device(client, "other@example.com")
        response = client.post(
            f"/devices/{setup['device']['id']}/pairing-code",
            headers=other["headers"],
        )
        assert response.status_code == 404


class TestCommands:
    def test_enqueue_and_fetch_marks_fetched(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        connection = _db()
        user_id = _user_id("user@example.com")
        names = matrix_store.enqueue_command(connection, user_id, "stop")
        assert names == ["Living room"]

        device_id = setup["device"]["id"]
        fetched = matrix_store.fetch_commands(connection, device_id, now=utcnow())
        assert fetched == ["stop"]
        # Fetch-and-ack: the command is not delivered twice.
        assert matrix_store.fetch_commands(connection, device_id, now=utcnow()) == []

    def test_fetch_order_preserved(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        connection = _db()
        user_id = _user_id("user@example.com")
        for command in ("pause", "stop"):
            matrix_store.enqueue_command(connection, user_id, command)
        fetched = matrix_store.fetch_commands(
            connection, setup["device"]["id"], now=utcnow()
        )
        assert fetched == ["pause", "stop"]

    def test_unknown_command_rejected(self, client: TestClient) -> None:
        _user_and_device(client)
        connection = _db()
        user_id = _user_id("user@example.com")
        with pytest.raises(matrix_store.MatrixLinkError):
            matrix_store.enqueue_command(connection, user_id, "explode")

    def test_stale_command_dropped_by_ttl(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        connection = _db()
        # A stop queued hours ago must not fire when the Pi comes back.
        old = utcnow().replace(year=utcnow().year - 1)
        connection.execute(
            "INSERT INTO commands (device_id, command, created_at) VALUES (?, ?, ?)",
            (setup["device"]["id"], "stop", iso(old)),
        )
        connection.commit()
        fetched = matrix_store.fetch_commands(
            connection, setup["device"]["id"], now=utcnow()
        )
        assert fetched == []
        # And it was acked, not left pending forever.
        pending = connection.execute(
            "SELECT COUNT(*) FROM commands WHERE device_id = ? AND fetched_at IS NULL",
            (setup["device"]["id"],),
        ).fetchone()[0]
        assert pending == 0

    def test_api_wait_zero_returns_empty_and_touches_last_seen(
        self, client: TestClient
    ) -> None:
        setup = _user_and_device(client)
        token = _pair(client, setup["device"]["pairing_code"])
        response = client.get(
            "/devices/commands",
            params={"wait": 0},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json() == {"commands": []}
        connection = _db()
        last_seen = connection.execute(
            "SELECT last_seen FROM devices WHERE id = ?", (setup["device"]["id"],)
        ).fetchone()["last_seen"]
        assert last_seen is not None
        # The recent poll makes the device online for the dashboard;
        # this poll reported no state, so the state is unknown.
        listed = client.get("/devices", headers=setup["headers"]).json()
        assert listed[0]["state"] == "unknown"

    def test_api_requires_device_token(self, client: TestClient) -> None:
        response = client.get("/devices/commands", params={"wait": 0})
        assert response.status_code == 401

    def test_api_delivers_enqueued_command(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        connection = _db()
        user_id = _user_id("user@example.com")
        matrix_store.enqueue_command(connection, user_id, "pause")
        token = _pair(client, setup["device"]["pairing_code"])
        response = client.get(
            "/devices/commands",
            params={"wait": 0},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.json()["commands"] == ["pause"]

    def test_dashboard_command_reaches_device_poll(
        self, client: TestClient
    ) -> None:
        setup = _user_and_device(client)
        token = _pair(client, setup["device"]["pairing_code"])
        response = client.post(
            f"/devices/{setup['device']['id']}/command",
            json={"command": "start"},
            headers=setup["headers"],
        )
        assert response.status_code == 200
        assert response.json() == {"queued": "start"}
        poll = client.get(
            "/devices/commands",
            params={"wait": 0},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert poll.json()["commands"] == ["start"]

    def test_dashboard_command_requires_auth(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        response = client.post(
            f"/devices/{setup['device']['id']}/command",
            json={"command": "start"},
        )
        assert response.status_code == 401

    def test_dashboard_command_unknown_command_rejected(
        self, client: TestClient
    ) -> None:
        setup = _user_and_device(client)
        response = client.post(
            f"/devices/{setup['device']['id']}/command",
            json={"command": "explode"},
            headers=setup["headers"],
        )
        assert response.status_code == 422

    def test_dashboard_command_rejects_other_users_device(
        self, client: TestClient
    ) -> None:
        setup = _user_and_device(client)
        other = _user_and_device(client, "other@example.com")
        response = client.post(
            f"/devices/{setup['device']['id']}/command",
            json={"command": "stop"},
            headers=other["headers"],
        )
        assert response.status_code == 404

    def test_reported_state_reaches_device_list(
        self, client: TestClient
    ) -> None:
        setup = _user_and_device(client)
        token = _pair(client, setup["device"]["pairing_code"])
        poll = client.get(
            "/devices/commands",
            params={"wait": 0, "state": "recording"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert poll.status_code == 200
        listed = client.get("/devices", headers=setup["headers"]).json()
        assert listed[0]["state"] == "recording"

    def test_unparseable_state_degrades_to_unknown(
        self, client: TestClient
    ) -> None:
        # A state the server cannot parse must not fail the poll
        # (command delivery keeps working): it reads back as unknown.
        setup = _user_and_device(client)
        token = _pair(client, setup["device"]["pairing_code"])
        response = client.get(
            "/devices/commands",
            params={"wait": 0, "state": "exploded"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["commands"] == []
        listed = client.get("/devices", headers=setup["headers"]).json()
        assert listed[0]["state"] == "unknown"


class TestNotifications:
    def _registered_user_with_events(
        self, client: TestClient, count: int
    ) -> None:
        setup = _user_and_device(client)
        matrix_store.link_by_pairing_code(
            _db(), setup["device"]["pairing_code"], "@user:example.com", "!room:ex"
        )
        token = _pair(client, setup["device"]["pairing_code"])
        _push_bark_events(client, token, count)

    def test_pending_notification_summarizes_events(self, client: TestClient) -> None:
        self._registered_user_with_events(client, count=3)
        pending = matrix_store.pending_notifications(
            _db(), utcnow(), min_interval_seconds=300
        )
        assert len(pending) == 1
        assert pending[0]["room_id"] == "!room:ex"
        assert "3 episode(s)" in pending[0]["message"]
        assert "30s" in pending[0]["message"]

    def test_unregistered_user_not_notified(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        token = _pair(client, setup["device"]["pairing_code"])
        _push_bark_events(client, token, count=2)
        assert matrix_store.pending_notifications(_db(), utcnow(), 300) == []

    def test_cursor_prevents_duplicates(self, client: TestClient) -> None:
        self._registered_user_with_events(client, count=2)
        connection = _db()
        pending = matrix_store.pending_notifications(connection, utcnow(), 300)
        matrix_store.mark_notified(
            connection, pending[0]["user_id"], pending[0]["cursor"], utcnow()
        )
        # Nothing new arrived: no second notification.
        assert matrix_store.pending_notifications(connection, utcnow(), 300) == []

    def test_min_interval_limits_rate(self, client: TestClient) -> None:
        # A dog barking continuously must not spam: one summary per
        # interval, covering everything since the cursor.
        self._registered_user_with_events(client, count=1)
        connection = _db()
        pending = matrix_store.pending_notifications(connection, utcnow(), 300)
        matrix_store.mark_notified(
            connection, pending[0]["user_id"], pending[0]["cursor"], utcnow()
        )
        # More barking arrives one second later.
        self._push_more_events(client)
        soon = utcnow()
        assert matrix_store.pending_notifications(connection, soon, 300) == []
        later = matrix_store.pending_notifications(
            connection, soon.replace(year=soon.year + 1), 300
        )
        assert len(later) == 1

    def _push_more_events(self, client: TestClient) -> None:
        # Second batch for the same device: continues the chain.
        from bark_monitor_cloud.chain import canonical_payload, hash_event

        connection = _db()
        device = connection.execute(
            "SELECT * FROM devices WHERE name = 'Living room'"
        ).fetchone()
        head = connection.execute(
            "SELECT hash FROM events WHERE device_id = ? ORDER BY id DESC LIMIT 1",
            (device["id"],),
        ).fetchone()["hash"]
        token_row = device["device_token"]
        prev = head
        events = []
        timestamp = "2026-09-18T19:00:00+00:00"
        payload = canonical_payload({"seconds": 7, "day": "2026-09-18"})
        hash_ = hash_event(timestamp, "bark", payload, prev)
        events.append(
            {
                "timestamp": timestamp,
                "kind": "bark",
                "payload": {"seconds": 7, "day": "2026-09-18"},
                "prev_hash": prev,
                "hash": hash_,
            }
        )
        response = client.post(
            "/ingest/push",
            json={"events": events, "last_device_event_id": 99},
            headers={"Authorization": f"Bearer {token_row}"},
        )
        assert response.status_code == 200
        assert response.json()["accepted"] == 1


class TestMatrixApi:
    """The dashboard Matrix tab backend: status + unlink."""

    def test_status_unlinked(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        response = client.get("/api/matrix", headers=setup["headers"])
        assert response.status_code == 200
        body = response.json()
        assert body["linked"] is False
        assert body["matrix_id"] is None
        assert body["last_notified_at"] is None
        # No BARK_CLOUD_MATRIX_* settings in the test env: no bot.
        assert body["configured"] is False
        assert body["bot_user_id"] == ""
        assert body["bot_homeserver"] == ""

    def test_status_linked_and_unlink(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        connection = _db()
        matrix_store.link_by_pairing_code(
            connection,
            setup["device"]["pairing_code"],
            "@user:example.com",
            "!room:ex",
        )

        response = client.get("/api/matrix", headers=setup["headers"])
        body = response.json()
        assert body["linked"] is True
        assert body["matrix_id"] == "@user:example.com"

        response = client.post("/api/matrix/unlink", headers=setup["headers"])
        assert response.status_code == 200
        body = response.json()
        assert body["linked"] is False
        assert body["matrix_id"] is None

        # The binding is really gone from the DB.
        row = _db().execute(
            "SELECT matrix_id, matrix_room_id, matrix_cursor FROM users"
            " WHERE email = 'user@example.com'"
        ).fetchone()
        assert row["matrix_id"] is None
        assert row["matrix_room_id"] is None
        assert row["matrix_cursor"] == 0

    def test_status_requires_session(self, client: TestClient) -> None:
        response = client.get("/api/matrix")
        assert response.status_code == 401

    def test_status_configured_flag(self, tmp_path: Path) -> None:
        # The same user flow against a server with the bot configured:
        # the dashboard shows which account to DM.
        os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
        os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "0"
        os.environ["BARK_CLOUD_MATRIX_USER_ID"] = "@bark:example.com"
        os.environ["BARK_CLOUD_MATRIX_HOMESERVER"] = "https://matrix.example.com"
        from bark_monitor_cloud import config

        config.get_settings.cache_clear()
        app = create_app(str(tmp_path / "matrix-api.db"))
        with TestClient(app) as client:
            client.post("/auth/magic", json={"email": "user@example.com"})
            connection = sqlite3.connect(str(tmp_path / "matrix-api.db"))
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT token FROM magic_links ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            connection.close()
            response = client.get("/auth/verify", params={"token": row["token"]})
            headers = {"Authorization": f"Bearer {response.json()['token']}"}

            body = client.get("/api/matrix", headers=headers).json()
            assert body["configured"] is True
            assert body["bot_user_id"] == "@bark:example.com"
            assert body["bot_homeserver"] == "https://matrix.example.com"
            assert body["linked"] is False
        # Do not leak the configured bot into other tests' settings cache.
        del os.environ["BARK_CLOUD_MATRIX_USER_ID"]
        del os.environ["BARK_CLOUD_MATRIX_HOMESERVER"]
        config.get_settings.cache_clear()


class TestStatus:
    def test_status_reports_devices_and_online(self, client: TestClient) -> None:
        setup = _user_and_device(client)
        connection = _db()
        user_id = _user_id("user@example.com")
        # The poller long-polled just now: the device is online.
        connection.execute(
            "UPDATE devices SET last_seen = ? WHERE id = ?",
            (iso(utcnow()), setup["device"]["id"]),
        )
        connection.commit()
        text = matrix_store.status_text(connection, user_id, utcnow())
        assert "Living room" in text
        assert "online" in text
        assert "never" in text  # no events pushed yet

    def test_status_no_devices(self, client: TestClient) -> None:
        # A signed-in user that has not added any device yet.
        client.post("/auth/magic", json={"email": "empty@example.com"})
        connection = _db()
        row = connection.execute(
            "SELECT token FROM magic_links ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        response = client.get("/auth/verify", params={"token": row["token"]})
        assert response.status_code == 200

        user_id = _user_id("empty@example.com")
        text = matrix_store.status_text(connection, user_id, utcnow())
        assert "No devices" in text
