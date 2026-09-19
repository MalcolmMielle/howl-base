"""Email notification channel: status/toggle API and push-time delivery.

Starts a local aiosmtpd relay and drives the real API: enable email
notifications, push bark events, assert a coalesced summary arrives —
and that the coalescing window suppresses the next push.
"""

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud.chain import GENESIS_HASH, canonical_payload, hash_event
from bark_monitor_cloud.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
    os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "0"
    os.environ.pop("BARK_CLOUD_SMTP_URL", None)
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    return TestClient(create_app(str(tmp_path / "test.db")))


class _Relay:
    """aiosmtpd handler collecting every delivered message."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    async def handle_DATA(self, server, session, envelope) -> str:  # noqa: ANN001
        self.messages.append(envelope.content.decode("utf-8", errors="replace"))
        return "250 OK"


def _chain(prev: str, n: int, start: int = 1) -> tuple[list[dict], str]:
    """Build a valid device-style chain of n bark events from prev."""
    events = []
    for i in range(start, start + n):
        timestamp = f"2025-06-{i:02d}T10:00:00+00:00"
        payload = canonical_payload({"seconds": 5, "day": f"2025-06-{i:02d}"})
        hash_ = hash_event(timestamp, "bark", payload, prev)
        events.append(
            {
                "timestamp": timestamp,
                "kind": "bark",
                "payload": {"seconds": 5, "day": f"2025-06-{i:02d}"},
                "prev_hash": prev,
                "hash": hash_,
            }
        )
        prev = hash_
    return events, prev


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


def _pair(client: TestClient, headers: dict, uid: str = "uid-123") -> str:
    response = client.post("/devices", json={"name": "Living room"}, headers=headers)
    assert response.status_code == 201
    device = response.json()
    pair = client.post(
        "/devices/pair",
        json={"pairing_code": device["pairing_code"], "device_uid": uid},
    )
    assert pair.status_code == 200
    return pair.json()["device_token"]


def _push(client: TestClient, device_token: str, events: list[dict]) -> dict:
    response = client.post(
        "/ingest/push",
        json={"events": events, "last_device_event_id": len(events)},
        headers={"Authorization": f"Bearer {device_token}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestEmailStatus:
    def test_defaults_to_disabled_unconfigured(
        self, client: TestClient
    ) -> None:
        headers = _auth_headers(client)
        response = client.get("/api/email", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["configured"] is False
        assert body["enabled"] is False
        assert body["email"] == "user@example.com"
        assert body["digest_time"] == "08:00"
        assert body["digest_tz"] is None
        assert body["last_notified_at"] is None

    def test_toggle_stores_schedule(self, client: TestClient) -> None:
        headers = _auth_headers(client)
        on = client.post(
            "/api/email/notify",
            json={"enabled": True, "digest_time": "07:30", "tz": "Europe/Zurich"},
            headers=headers,
        )
        assert on.status_code == 200
        body = on.json()
        assert body["enabled"] is True
        assert body["digest_time"] == "07:30"
        assert body["digest_tz"] == "Europe/Zurich"
        # Disabling keeps the schedule for the next opt-in; an absent
        # digest_time / tz in a request keeps the stored values.
        off = client.post(
            "/api/email/notify", json={"enabled": False}, headers=headers
        )
        body = off.json()
        assert body["enabled"] is False
        assert body["digest_time"] == "07:30"
        assert body["digest_tz"] == "Europe/Zurich"

    def test_rejects_bad_digest_time(self, client: TestClient) -> None:
        headers = _auth_headers(client)
        for bad in ("24:00", "8:00", "08:5", "08:60", "garbage"):
            response = client.post(
                "/api/email/notify",
                json={"enabled": True, "digest_time": bad},
                headers=headers,
            )
            assert response.status_code == 422, bad

    def test_requires_session(self, client: TestClient) -> None:
        assert client.get("/api/email").status_code == 401


class TestEmailDigest:
    """The digest loop: per-user local time, once per local date.

    2025-06-09/10, CEST (Zurich, UTC+2) and PDT (Vancouver, UTC-7):
    08:30 in Zurich is 06:30Z, 08:30 in Vancouver is 15:30Z — the same
    "08:30" arrives nine wall-clock hours apart. A user is due once
    their local time of day has passed their digest time and nothing
    has gone out on their local date yet; a digest time already past
    fires on the first check (catch-up), and a day with no new barks
    sends nothing.
    """

    def _enable(
        self, client: TestClient, headers: dict, tz: str, time: str
    ) -> None:
        response = client.post(
            "/api/email/notify",
            json={"enabled": True, "digest_time": time, "tz": tz},
            headers=headers,
        )
        assert response.json()["enabled"] is True

    def test_digest_arrives_at_each_users_local_time(
        self, client: TestClient
    ) -> None:
        aiosmtpd_controller = pytest.importorskip("aiosmtpd.controller")
        from bark_monitor_cloud import config, email_notifier

        utc = timezone.utc
        zurich_headers = _auth_headers(client, "zurich@example.com")
        zurich_token = _pair(client, zurich_headers, uid="uid-zurich")
        vancouver_headers = _auth_headers(client, "vancouver@example.com")
        vancouver_token = _pair(client, vancouver_headers, uid="uid-vancouver")
        events_z, prev_z = _chain(GENESIS_HASH, 2)
        events_v, _ = _chain(GENESIS_HASH, 2)
        _push(client, zurich_token, events_z)
        _push(client, vancouver_token, events_v)
        self._enable(client, zurich_headers, "Europe/Zurich", "08:30")
        self._enable(client, vancouver_headers, "America/Vancouver", "08:30")

        relay = _Relay()
        controller = aiosmtpd_controller.Controller(
            relay, hostname="127.0.0.1", port=8025
        )
        controller.start()
        db = client.app.state.db
        try:
            os.environ["BARK_CLOUD_SMTP_URL"] = "smtp://127.0.0.1:8025?tls=none"
            config.get_settings.cache_clear()

            # Pushing events alone sends nothing — delivery is the
            # scheduler's job now.
            assert relay.messages == []

            # Zurich 07:30 June 10: not due yet. Vancouver is at
            # 22:30 June 9 — their digest time has passed and nothing
            # was sent on their June 9, so the digest catches up.
            now = datetime(2025, 6, 10, 5, 30, tzinfo=utc)
            assert email_notifier.send_due_digests(db, now=now) == 1
            assert "vancouver@example.com" in relay.messages[0]

            # Zurich 08:15: still before their 08:30.
            now = datetime(2025, 6, 10, 6, 15, tzinfo=utc)
            assert email_notifier.send_due_digests(db, now=now) == 0

            # Zurich 08:30: their turn, to the minute.
            now = datetime(2025, 6, 10, 6, 30, tzinfo=utc)
            assert email_notifier.send_due_digests(db, now=now) == 1
            assert "zurich@example.com" in relay.messages[1]
            assert "episode(s)" in relay.messages[1]

            # Zurich 08:45, same local day: no second digest.
            now = datetime(2025, 6, 10, 6, 45, tzinfo=utc)
            assert email_notifier.send_due_digests(db, now=now) == 0

            # Vancouver 08:30 June 10: no barks since their last
            # digest, so nothing goes out even though the time passed.
            now = datetime(2025, 6, 10, 15, 30, tzinfo=utc)
            assert email_notifier.send_due_digests(db, now=now) == 0

            # Next Zurich morning with new barks: covers only the new
            # events, not a replay from the beginning.
            more_z, _ = _chain(prev_z, 2, start=3)
            _push(client, zurich_token, more_z)
            now = datetime(2025, 6, 11, 6, 30, tzinfo=utc)
            assert email_notifier.send_due_digests(db, now=now) == 1
            assert len(relay.messages) == 3
            assert "2 episode(s), 10s" in relay.messages[2], relay.messages[2][:200]
        finally:
            controller.stop()
            os.environ.pop("BARK_CLOUD_SMTP_URL", None)
            config.get_settings.cache_clear()

    def test_disabled_user_gets_no_email(self, client: TestClient) -> None:
        aiosmtpd_controller = pytest.importorskip("aiosmtpd.controller")
        from bark_monitor_cloud import config, email_notifier

        headers = _auth_headers(client)
        device_token = _pair(client, headers)
        events, _ = _chain(GENESIS_HASH, 2)
        _push(client, device_token, events)
        # Enable, then opt back out: the disabled account is invisible
        # to the loop even at its local digest hour.
        response = client.post(
            "/api/email/notify", json={"enabled": True}, headers=headers
        )
        assert response.json()["enabled"] is True
        client.post(
            "/api/email/notify", json={"enabled": False}, headers=headers
        )

        relay = _Relay()
        controller = aiosmtpd_controller.Controller(
            relay, hostname="127.0.0.1", port=8025
        )
        controller.start()
        try:
            os.environ["BARK_CLOUD_SMTP_URL"] = "smtp://127.0.0.1:8025?tls=none"
            config.get_settings.cache_clear()
            now = datetime(2025, 6, 10, 8, 30, tzinfo=timezone.utc)
            sent = email_notifier.send_due_digests(
                client.app.state.db, now=now
            )
            assert sent == 0
            assert relay.messages == []
        finally:
            controller.stop()
            os.environ.pop("BARK_CLOUD_SMTP_URL", None)
            config.get_settings.cache_clear()
