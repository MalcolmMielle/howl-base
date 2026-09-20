"""Free-tier limits, roles, and the waitlist door.

There is no billing: limits come from ``users.role`` through
``limits.get_limits`` (the single enforcement point). Covers:

- devices: a free-tier account stops at one (structured 403
  ``limit_exceeded`` naming the limit and the waitlist), the owner
  is unlimited;
- audio upload: refused for the free tier, allowed for the owner;
- evidence reports: refused for the free tier, allowed for the owner;
- retention: the default 3-day window prunes at ingest, reports the
  dropped count in the ack, and no endpoint leaks older events;
- the mailing waitlist: public subscribe (no account), dedup,
  owner-only read, and the external-list override;
- ``role`` is not writable through any endpoint: every body model
  rejects unknown fields (422) and no code path updates the column.
"""

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud.chain import GENESIS_HASH, canonical_payload, hash_event
from bark_monitor_cloud.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
    # The product default (3 days) — pinned so other suites' overrides
    # cannot change what these tests assert.
    os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "3"
    # The built-in waitlist (an external list overrides it below).
    os.environ["BARK_CLOUD_WAITLIST_URL"] = ""
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    return TestClient(create_app(str(tmp_path / "test.db")))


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
        json={
            "pairing_code": device["pairing_code"],
            "device_uid": f"uid-{email}",
        },
    )
    assert pair.status_code == 200
    return {
        "device": device,
        "device_token": pair.json()["device_token"],
        "headers": headers,
    }


def _set_role(email: str, role: str) -> None:
    """The only way role ever changes: the operator, in the database."""
    connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
    connection.execute("UPDATE users SET role = ? WHERE email = ?", (role, email))
    connection.commit()
    connection.close()


def _role_of(email: str) -> str:
    connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        "SELECT role FROM users WHERE email = ?", (email,)
    ).fetchone()
    connection.close()
    return row["role"]


def _chain_events(n: int, days_back_first: int) -> list[dict]:
    """A valid bark chain of n events, one per day, oldest first."""
    events = []
    prev = GENESIS_HASH
    now = datetime.now(tz=timezone.utc)
    for i in range(n):
        when = now - timedelta(days=days_back_first - i)
        timestamp = when.strftime("%Y-%m-%dT%H:%M:%S+00:00")
        day = when.strftime("%Y-%m-%d")
        payload = canonical_payload({"seconds": 10, "day": day})
        hash_ = hash_event(timestamp, "bark", payload, prev)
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


def _activity_event(day: str, seconds: int, label: str, prev_hash: str) -> dict:
    timestamp = f"{day}T18:00:00+00:00"
    payload = canonical_payload(
        {"seconds": seconds, "label": label, "audio_path": "", "uid": f"uid-{label}"}
    )
    hash_ = hash_event(timestamp, "activity", payload, prev_hash)
    return {
        "timestamp": timestamp,
        "kind": "activity",
        "payload": {
            "seconds": seconds,
            "label": label,
            "audio_path": "",
            "uid": f"uid-{label}",
        },
        "prev_hash": prev_hash,
        "hash": hash_,
    }


def _push(client: TestClient, pair: dict, events: list[dict]) -> dict:
    response = client.post(
        "/ingest/push",
        json={"events": events, "last_device_event_id": len(events)},
        headers={"Authorization": f"Bearer {pair['device_token']}"},
    )
    assert response.status_code == 200, response.json()
    return response.json()


def _assert_limit_error(response: TestClient, limit: str) -> dict:
    """The structured 4xx: stable error code, which limit, and the
    human-friendly waitlist message."""
    assert response.status_code == 403
    detail = response.json()["detail"]
    assert detail["error"] == "limit_exceeded"
    assert detail["limit"] == limit
    assert "Join the waitlist" in detail["message"]
    return detail


class TestDeviceLimit:
    def test_free_tier_one_device(self, client: TestClient) -> None:
        headers = _auth_headers(client)
        first = client.post("/devices", json={"name": "one"}, headers=headers)
        assert first.status_code == 201
        second = client.post("/devices", json={"name": "two"}, headers=headers)
        _assert_limit_error(second, "devices")

    def test_owner_unlimited_devices(self, client: TestClient) -> None:
        email = "owner@example.com"
        headers = _auth_headers(client, email)
        _set_role(email, "owner")
        for name in ("one", "two", "three"):
            response = client.post("/devices", json={"name": name}, headers=headers)
            assert response.status_code == 201


class TestAudioLimit:
    def _prepare(self, client: TestClient, email: str) -> dict:
        pair = _pair(client, email)
        events = _chain_events(1, 0)
        _push(client, pair, events)
        # Grant consent so the *limit* is what refuses, not consent.
        granted = client.post(
            f"/devices/{pair['device']['id']}/audio-consent?granted=true",
            headers=pair["headers"],
        )
        assert granted.status_code == 200
        return pair

    def test_free_tier_refused(self, client: TestClient) -> None:
        pair = self._prepare(client, "user@example.com")
        response = client.post(
            "/ingest/audio-url",
            json={"event_hash": "irrelevant", "size_bytes": 10},
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        _assert_limit_error(response, "audio")
        # The direct PUT route is gated the same way.
        direct = client.put(
            f"/ingest/audio/{'a' * 64}",
            content=b"",
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        _assert_limit_error(direct, "audio")

    def test_owner_allowed(self, client: TestClient) -> None:
        email = "owner@example.com"
        pair = self._prepare(client, email)
        _set_role(email, "owner")
        events = _chain_events(1, 0)
        response = client.post(
            "/ingest/audio-url",
            json={"event_hash": events[0]["hash"]},
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        assert response.status_code == 200
        upload = client.put(
            response.json()["upload_url"],
            content=b"fake flac bytes",
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        assert upload.status_code == 204


class TestReportLimit:
    def _episode(self, client: TestClient, email: str) -> tuple[dict, str]:
        pair = _pair(client, email)
        bark = _chain_events(1, 0)
        activity = _activity_event(
            datetime.now(tz=timezone.utc).strftime("%Y-%m-%d"),
            12,
            "Doorbell",
            bark[0]["hash"],
        )
        _push(client, pair, bark + [activity])
        return pair, activity["hash"]

    def test_free_tier_refused(self, client: TestClient) -> None:
        pair, activity_hash = self._episode(client, "user@example.com")
        response = client.get(
            f"/api/evidence/{pair['device']['id']}/{activity_hash}",
            headers=pair["headers"],
        )
        _assert_limit_error(response, "reports")

    def test_owner_allowed(self, client: TestClient) -> None:
        email = "owner@example.com"
        pair, activity_hash = self._episode(client, email)
        _set_role(email, "owner")
        response = client.get(
            f"/api/evidence/{pair['device']['id']}/{activity_hash}",
            headers=pair["headers"],
        )
        assert response.status_code == 200
        assert response.content.startswith(b"%PDF")


class TestRetentionWindow:
    def test_push_prunes_to_three_days(self, client: TestClient) -> None:
        pair = _pair(client)
        result = _push(client, pair, _chain_events(30, 29))
        assert result["accepted"] == 30
        # The last 3 days survive; the rest is dropped and reported in
        # the ack so the device-side log can say what the mirror kept.
        # (The event exactly 3 days old falls outside the window: the
        # cutoff keeps the microsecond of "now", the event does not.)
        assert result["pruned"] == 27
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        count = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        connection.close()
        assert count == 3

    def test_owner_keeps_everything(self, client: TestClient) -> None:
        email = "owner@example.com"
        pair = _pair(client, email)
        _set_role(email, "owner")
        result = _push(client, pair, _chain_events(30, 29))
        assert result["pruned"] == 0
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        count = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        connection.close()
        assert count == 30

    def test_no_endpoint_leaks_older_events(self, client: TestClient) -> None:
        """The window is enforced on reads too: a downgrade cannot
        expose what the free tier must not see, even before the
        pruning sweep has run again."""
        email = "user@example.com"
        pair = _pair(client, email)
        # Push while owner: everything is stored, nothing pruned.
        _set_role(email, "owner")
        _push(client, pair, _chain_events(30, 29))
        days = client.get(
            "/api/days",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        assert len(days) == 30

        # The operator downgrades the account without a restart: the
        # old events are still in the database, but they must not
        # leak through any read endpoint — not even as a count.
        _set_role(email, "user")
        days = client.get(
            "/api/days",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        assert len(days) == 3
        integrity = client.get(
            "/api/integrity",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        assert integrity["event_count"] == 3
        assert integrity["verified"] is True


class TestMe:
    def test_free_tier_shape(self, client: TestClient) -> None:
        headers = _auth_headers(client)
        body = client.get("/api/me", headers=headers).json()
        assert body["role"] == "user"
        assert body["history_days"] == 3
        assert body["max_devices"] == 1
        assert body["audio_allowed"] is False
        assert body["reports_allowed"] is False
        # No external list configured: the door is the cloud's own
        # waitlist page.
        assert body["waitlist_url"] == "/#/waitlist"

    def test_owner_shape(self, client: TestClient) -> None:
        email = "owner@example.com"
        headers = _auth_headers(client, email)
        _set_role(email, "owner")
        body = client.get("/api/me", headers=headers).json()
        assert body["role"] == "owner"
        assert body["history_days"] is None
        assert body["max_devices"] is None
        assert body["audio_allowed"] is True
        assert body["reports_allowed"] is True

    def test_unknown_role_fails_closed(self, client: TestClient) -> None:
        email = "user@example.com"
        headers = _auth_headers(client, email)
        _set_role(email, "banana")  # a typo must not grant unlimited
        body = client.get("/api/me", headers=headers).json()
        assert body["role"] == "user"
        assert body["max_devices"] == 1


class TestRoleNotWritable:
    """No API endpoint may write ``role`` — it is operator-only, set
    directly in the database. Endpoints with a request body reject
    unknown fields (422 via pydantic extra="forbid"); body-less
    endpoints have nothing to parse, so the assertion there is on the
    database. In every case the stored role must survive the attempt.
    """

    EMAIL = "user@example.com"

    def _attempt(self, client: TestClient) -> None:
        headers = _auth_headers(client, self.EMAIL)
        # A device to drive the device-token endpoints with.
        created = client.post("/devices", json={"name": "d"}, headers=headers)
        assert created.status_code == 201
        device = created.json()
        device_token = client.post(
            "/devices/pair",
            json={"pairing_code": device["pairing_code"], "device_uid": "uid-x"},
        ).json()["device_token"]

        # Body models refuse unknown fields outright.
        assert (
            client.post(
                "/auth/magic", json={"email": "x@example.com", "role": "owner"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/devices", json={"name": "d", "role": "owner"}, headers=headers
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/devices/pair",
                json={"pairing_code": "nope", "device_uid": "x", "role": "owner"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/email/notify",
                json={"enabled": True, "role": "owner"},
                headers=headers,
            ).status_code
            == 422
        )

        # Endpoints without a body model have nothing to write: the
        # attempt is ignored — the database is the assertion below.
        client.post("/api/matrix/unlink", json={"role": "owner"}, headers=headers)
        client.post(
            f"/devices/{device['id']}/audio-consent?granted=true&role=owner",
            headers=headers,
        )
        client.post(
            "/ingest/push",
            json={"events": [], "last_device_event_id": 0, "role": "owner"},
            headers={"Authorization": f"Bearer {device_token}"},
        )

    def test_role_survives_every_endpoint(self, client: TestClient) -> None:
        self._attempt(client)
        assert _role_of(self.EMAIL) == "user"


class TestWaitlist:
    """The mailing waitlist: leave an email, no account required."""

    def test_subscribe_public_and_dedup(self, client: TestClient) -> None:
        # No session header: joining the list needs no account.
        first = client.post("/waitlist", json={"email": "someone@example.com"})
        assert first.status_code == 201
        assert first.json()["status"] == "subscribed"
        assert "we'll email you" in first.json()["message"]

        # Re-subscription is friendly, and deduplicates (lowercased).
        again = client.post("/waitlist", json={"email": "Someone@Example.com"})
        assert again.status_code == 201
        assert again.json()["status"] == "already_subscribed"

        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT email FROM waitlist").fetchall()
        connection.close()
        assert [row["email"] for row in rows] == ["someone@example.com"]

    def test_invalid_email_rejected(self, client: TestClient) -> None:
        response = client.post("/waitlist", json={"email": "not-an-email"})
        assert response.status_code == 422

    def test_unknown_fields_rejected(self, client: TestClient) -> None:
        """Same discipline as everywhere else: ``role`` is not
        writable through any endpoint, including this one."""
        response = client.post(
            "/waitlist", json={"email": "x@example.com", "role": "owner"}
        )
        assert response.status_code == 422

    def test_owner_reads_the_list(self, client: TestClient) -> None:
        for email in ("a@example.com", "b@example.com"):
            assert client.post("/waitlist", json={"email": email}).status_code == 201
        # A free-tier account cannot read it: the list is the
        # operator's.
        user_headers = _auth_headers(client)
        assert client.get("/api/waitlist", headers=user_headers).status_code == 403

        _set_role("user@example.com", "owner")
        listing = client.get("/api/waitlist", headers=user_headers).json()
        assert [entry["email"] for entry in listing] == [
            "a@example.com",
            "b@example.com",
        ]

    def test_external_list_overrides_the_link(self, tmp_path: Path) -> None:
        """BARK_CLOUD_WAITLIST_URL: point the door at a hosted mailing
        list and every waitlist pointer uses it."""
        external = "https://lists.example.com/bark-monitor/signup"
        os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
        os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "ext.db")
        os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "3"
        os.environ["BARK_CLOUD_WAITLIST_URL"] = external
        from bark_monitor_cloud import config

        config.get_settings.cache_clear()
        try:
            client = TestClient(create_app(str(tmp_path / "ext.db")))
            headers = _auth_headers(client)
            client.post("/devices", json={"name": "one"}, headers=headers)
            second = client.post("/devices", json={"name": "two"}, headers=headers)
            detail = second.json()["detail"]
            assert detail["error"] == "limit_exceeded"
            assert external in detail["message"]
            assert (
                client.get("/api/me", headers=headers).json()["waitlist_url"]
                == external
            )
        finally:
            os.environ["BARK_CLOUD_WAITLIST_URL"] = ""
            config.get_settings.cache_clear()


class TestMigration:
    def test_role_column_with_default(self, client: TestClient) -> None:
        """Fresh and migrated databases alike: every account starts as
        the free tier ('user'), the owner is opt-in by hand."""
        _auth_headers(client, "someone@example.com")
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.row_factory = sqlite3.Row
        user = connection.execute(
            "SELECT * FROM users WHERE email = 'someone@example.com'"
        ).fetchone()
        connection.close()
        assert "role" in user.keys()
        assert user["role"] == "user"
