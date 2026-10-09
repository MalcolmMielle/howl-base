"""End-to-end cloud API tests through the FastAPI TestClient.

Covers: magic-link auth, device create/pair/push lifecycle, chain
verification at ingest (accept valid, reject tampered), day totals
mirroring, dashboard reads, and cross-user isolation.
"""


import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud.chain import GENESIS_HASH, canonical_payload, hash_event
from bark_monitor_cloud.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    # Fresh DB per test; fixed secret so tokens verify across calls.
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
    # Other suites' fixtures set this to 7; these tests assert full
    # history, so pin it off (order-independent no matter what ran
    # earlier in this pytest process).
    os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "0"
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    app = create_app(str(tmp_path / "test.db"))
    return TestClient(app)


def _make_chain(n: int) -> list[dict]:
    """Build a valid device-style chain of n bark events.

    Mirrors the real device: `append` injects the device-local ``day``
    key into bark payloads, so cloud-side tests must too.
    """
    events = []
    prev = GENESIS_HASH
    for i in range(n):
        timestamp = f"2025-06-0{i + 1}T10:00:00+00:00"
        payload = canonical_payload(
            {"seconds": 5 * (i + 1), "day": f"2025-06-0{i + 1}"}
        )
        hash_ = hash_event(timestamp, "bark", payload, prev)
        events.append(
            {
                "timestamp": timestamp,
                "kind": "bark",
                "payload": {"seconds": 5 * (i + 1), "day": f"2025-06-0{i + 1}"},
                "prev_hash": prev,
                "hash": hash_,
            }
        )
        prev = hash_
    return events

def _auth_headers(client: TestClient, email: str = "user@example.com") -> dict:
    client.post("/auth/magic", json={"email": email})
    # Dev sender prints the link; grab the token from the last row.
    connection = sqlite3.connect(
        os.environ["BARK_CLOUD_DATABASE_PATH"]
    )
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
            "device_uid": "uid-123",
        },
    )
    assert pair.status_code == 200
    return {
        "device": device,
        "device_token": pair.json()["device_token"],
        "headers": headers,
    }


class TestAuth:
    def test_magic_link_flow_creates_user(self, client: TestClient) -> None:
        headers = _auth_headers(client, "new@example.com")
        assert headers["Authorization"].startswith("Bearer ")

    def test_bad_token_rejected(self, client: TestClient) -> None:
        response = client.get("/auth/verify", params={"token": "nope"})
        assert response.status_code == 404

    def test_expired_link_rejected(self, client: TestClient) -> None:
        _auth_headers(client)
        # Request a second link: the first was consumed, this one is fresh
        client.post("/auth/magic", json={"email": "user@example.com"})
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.execute(
            "UPDATE magic_links SET expires_at = '2020-01-01T00:00:00+00:00'"
        )
        connection.commit()
        connection.close()
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT token FROM magic_links LIMIT 1"
        ).fetchone()
        connection.close()
        response = client.get("/auth/verify", params={"token": row["token"]})
        assert response.status_code == 410


class TestDevices:
    def test_create_and_list(self, client: TestClient) -> None:
        pair = _pair(client)
        response = client.get("/devices", headers=pair["headers"])
        assert response.status_code == 200
        devices = response.json()
        assert len(devices) == 1
        assert devices[0]["name"] == "Living room"

    def test_device_state_defaults_offline(self, client: TestClient) -> None:
        # The command poller is what writes last_seen: a device that
        # has never polled (or polled long ago) is offline.
        pair = _pair(client)
        devices = client.get("/devices", headers=pair["headers"]).json()
        assert devices[0]["state"] == "offline"

    def test_create_with_location_and_audio(self, client: TestClient) -> None:
        headers = _auth_headers(client, "owner@example.com")
        created = client.post(
            "/devices",
            json={
                "name": "Front porch",
                "location": "Entrance",
                "record_audio": True,
            },
            headers=headers,
        )
        assert created.status_code == 201
        device = created.json()
        # location is stored and round-trips through the list endpoint.
        assert device["location"] == "Entrance"
        # record_audio seeds the device audio consent on creation.
        assert device["audio_consent"] is True
        listed = client.get("/devices", headers=headers).json()
        by_name = {d["name"]: d for d in listed}
        assert by_name["Front porch"]["location"] == "Entrance"
        assert by_name["Front porch"]["audio_consent"] is True

    def test_create_defaults_no_audio_and_blank_location(
        self, client: TestClient
    ) -> None:
        headers = _auth_headers(client, "owner2@example.com")
        created = client.post(
            "/devices",
            json={"name": "Garage Pi"},
            headers=headers,
        )
        assert created.status_code == 201
        device = created.json()
        assert device["location"] == ""
        assert device["audio_consent"] is False

    def test_pair_binds_device_uid(self, client: TestClient) -> None:
        pair = _pair(client)
        # The one-time pairing code is consumed.
        again = client.post(
            "/devices/pair",
            json={
                "pairing_code": pair["device"]["pairing_code"],
                "device_uid": "uid-123",
            },
        )
        # The code was cleared on pairing: unknown.
        assert again.status_code == 404

    def test_repairing_the_same_device_maps_back_to_its_row(
        self, client: TestClient
    ) -> None:
        """A reinstall keeps the stable device uid, so re-pairing the
        SAME cloud device (regenerated code) must succeed — the uid is
        already bound to exactly that row."""
        pair = _pair(client)
        regenerated = client.post(
            f"/devices/{pair['device']['id']}/pairing-code",
            headers=pair["headers"],
        )
        assert regenerated.status_code == 200
        again = client.post(
            "/devices/pair",
            json={
                "pairing_code": regenerated.json()["pairing_code"],
                "device_uid": "uid-123",
            },
        )
        assert again.status_code == 200
        assert again.json()["device_name"] == pair["device"]["name"]

    def test_pairing_a_new_device_row_moves_the_machine(
        self, client: TestClient
    ) -> None:
        """One machine, one cloud device — but a machine may MOVE to a
        new device row (the user replaced their device entry). It used
        to crash on the device_uid UNIQUE constraint (500), then to
        409 with a delete-it-yourself message. Now it pairs, retiring
        the old row: its recorder token stops working, the uid is
        freed, and a fresh pairing code makes it show as an honest
        empty slot instead of a lying 'paired' badge."""
        pair = _pair(client)  # "Living room" owns uid-123
        # A second device needs the owner role (free tier = 1): the
        # operator sets it directly in the database.
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.execute(
            "UPDATE users SET role = 'owner' WHERE email = 'user@example.com'"
        )
        connection.commit()
        connection.close()
        second = client.post(
            "/devices", json={"name": "Kitchen Pi"}, headers=pair["headers"]
        )
        assert second.status_code == 201
        response = client.post(
            "/devices/pair",
            json={
                "pairing_code": second.json()["pairing_code"],
                "device_uid": "uid-123",
            },
        )
        assert response.status_code == 200
        assert response.json()["device_name"] == "Kitchen Pi"

        devices = {d["id"]: d for d in client.get(
            "/devices", headers=pair["headers"]
        ).json()}
        old = devices[pair["device"]["id"]]
        new = devices[second.json()["id"]]
        # The new row owns the machine; the old row is an empty slot.
        assert new["pairing_code"] is None
        assert old["pairing_code"] is not None
        # The old recorder's token no longer authenticates.
        poll = client.get(
            "/devices/commands",
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        assert poll.status_code == 401
        # The new token does.
        poll = client.get(
            "/devices/commands",
            headers={"Authorization": f"Bearer {response.json()['device_token']}"},
        )
        assert poll.status_code == 200

    def test_uid_clash_across_accounts_leaks_no_device_names(
        self, client: TestClient
    ) -> None:
        """A code is the only credential on /devices/pair: an attempt to
        bind another account's machine must 409 without naming it."""
        # The owner's machine (uid-123, "Living room") is already paired.
        _pair(client, "owner@example.com")
        stranger = _auth_headers(client, "stranger@example.com")
        device = client.post("/devices", json={"name": "Evil Pi"}, headers=stranger)
        assert device.status_code == 201
        response = client.post(
            "/devices/pair",
            json={
                "pairing_code": device.json()["pairing_code"],
                "device_uid": "uid-123",
            },
        )
        assert response.status_code == 409
        assert "another account" in response.json()["detail"]
        assert "Living room" not in response.json()["detail"]

    def test_unpair_from_the_dashboard(self, client: TestClient) -> None:
        """Cloud-initiated re-pair: the owner resets the pairing and the
        running recorder's token stops authenticating (its poller sees
        the 401 and re-runs the pairing wizard); the freed row is an
        honest empty slot the same machine can claim again."""
        pair = _pair(client)
        response = client.post(
            f"/devices/{pair['device']['id']}/unpair",
            headers=pair["headers"],
        )
        assert response.status_code == 200
        out = response.json()
        assert out["pairing_code"] is not None
        # The old recorder token is dead: its next poll gets a 401.
        poll = client.get(
            "/devices/commands",
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        assert poll.status_code == 401
        # The uid was freed: the same machine claims the slot again.
        again = client.post(
            "/devices/pair",
            json={
                "pairing_code": out["pairing_code"],
                "device_uid": "uid-123",
            },
        )
        assert again.status_code == 200
        assert again.json()["device_name"] == pair["device"]["name"]

    def test_unpair_requires_ownership(self, client: TestClient) -> None:
        pair = _pair(client, "owner@example.com")
        other = _auth_headers(client, "other@example.com")
        response = client.post(
            f"/devices/{pair['device']['id']}/unpair", headers=other
        )
        assert response.status_code == 404

    def test_delete_requires_ownership(self, client: TestClient) -> None:
        pair = _pair(client, "owner@example.com")
        other = _auth_headers(client, "other@example.com")
        response = client.delete(
            f"/devices/{pair['device']['id']}", headers=other
        )
        assert response.status_code == 404

    def test_audio_consent_toggle(self, client: TestClient) -> None:
        """Consent is off by default, grants and withdraws cleanly.

        Regression test: the UPDATE had its SQL string, values tuple and
        device_id passed as three separate execute() arguments, so every
        toggle crashed the endpoint with a 500.
        """
        pair = _pair(client)
        device_id = pair["device"]["id"]
        headers = pair["headers"]

        devices = client.get("/devices", headers=headers).json()
        assert devices[0]["audio_consent"] is False

        grant = client.post(
            f"/devices/{device_id}/audio-consent",
            params={"granted": True},
            headers=headers,
        )
        assert grant.status_code == 200
        assert grant.json() == {"audio_consent": True}
        assert client.get("/devices", headers=headers).json()[0][
            "audio_consent"
        ] is True

        withdraw = client.post(
            f"/devices/{device_id}/audio-consent",
            params={"granted": False},
            headers=headers,
        )
        assert withdraw.status_code == 200
        assert withdraw.json() == {"audio_consent": False}
        assert client.get("/devices", headers=headers).json()[0][
            "audio_consent"
        ] is False

    def test_audio_consent_requires_ownership(self, client: TestClient) -> None:
        pair = _pair(client, "owner@example.com")
        other = _auth_headers(client, "intruder@example.com")
        response = client.post(
            f"/devices/{pair['device']['id']}/audio-consent",
            params={"granted": True},
            headers=other,
        )
        assert response.status_code == 404


class TestIngest:
    def test_push_and_ack(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        events = _make_chain(3)
        response = client.post(
            "/ingest/push",
            json={"events": events, "last_device_event_id": 3},
            headers=token_headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["accepted"] == 3
        assert body["duplicate"] == 0
        assert body["acked_event_id"] == 3

        # Re-push the same batch: all duplicates, ack unchanged.
        response = client.post(
            "/ingest/push",
            json={"events": events, "last_device_event_id": 3},
            headers=token_headers,
        )
        assert response.json()["duplicate"] == 3

    def test_push_extends_with_segment(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        chain_events = _make_chain(3)
        client.post(
            "/ingest/push",
            json={"events": chain_events, "last_device_event_id": 3},
            headers=token_headers,
        )

        # Push only events 2 and 3 (the segment after the acked head 1).
        response = client.post(
            "/ingest/push",
            json={"events": chain_events[1:], "last_device_event_id": 3},
            headers=token_headers,
        )
        assert response.status_code == 200
        assert response.json()["duplicate"] == 2

    def test_tampered_event_rejected(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        events = _make_chain(3)
        # Tamper: swap the payload seconds after hashing.
        events[1]["payload"]["seconds"] = 999
        response = client.post(
            "/ingest/push",
            json={"events": events, "last_device_event_id": 3},
            headers=token_headers,
        )
        assert response.status_code == 409

    def test_forged_prev_hash_rejected(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        events = _make_chain(3)
        client.post(
            "/ingest/push",
            json={"events": events, "last_device_event_id": 3},
            headers=token_headers,
        )
        # A new event claiming the wrong prev_hash.
        timestamp = "2025-06-10T10:00:00+00:00"
        payload = canonical_payload({"seconds": 1, "day": "2025-06-10"})
        forged = hash_event(timestamp, "bark", payload, GENESIS_HASH)
        response = client.post(
            "/ingest/push",
            json={
                "events": [
                    {
                        "timestamp": timestamp,
                        "kind": "bark",
                        "payload": {"seconds": 1, "day": "2025-06-10"},
                        "prev_hash": GENESIS_HASH,
                        "hash": forged,
                    }
                ],
                "last_device_event_id": 4,
            },
            headers=token_headers,
        )
        assert response.status_code == 409

    def test_day_totals_derived(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        response = client.post(
            "/ingest/push",
            json={
                "events": _make_chain(2),
                "last_device_event_id": 2,
            },
            headers=token_headers,
        )
        assert response.status_code == 200

        days = client.get(
            "/api/days", params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        # Derived from the verified events: 5 + 10 seconds on the days
        # the payloads carry (not any server-side timezone guess).
        assert days == {"2025-06-01": 5, "2025-06-02": 10}

    def test_legacy_day_totals_field_ignored(self, client: TestClient) -> None:
        """Devices on the old protocol still sync (field ignored)."""
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        response = client.post(
            "/ingest/push",
            json={
                "events": _make_chain(1),
                "day_totals": [{"day": "2025-06-01", "seconds": 999}],
                "last_device_event_id": 1,
            },
            headers=token_headers,
        )
        assert response.status_code == 200
        days = client.get(
            "/api/days", params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        # Derived, not mirrored: the bogus 999 never lands.
        assert days == {"2025-06-01": 5}


class TestDashboard:
    def test_days_and_integrity(self, client: TestClient) -> None:
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}
        client.post(
            "/ingest/push",
            json={
                "events": _make_chain(2),
                "last_device_event_id": 2,
            },
            headers=token_headers,
        )
        integrity = client.get(
            "/api/integrity",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        assert integrity["verified"] is True
        assert integrity["event_count"] == 2

    def test_event_count_ignores_recording_bookkeeping(
        self, client: TestClient
    ) -> None:
        """"Events mirrored" counts dog-related events only: recording
        start/stop bookkeeping is mirrored and verified for chain
        integrity, but a device that only ran briefly shows 0 events
        mirrored, and a bark inside a session counts once."""
        pair = _pair(client)
        token_headers = {"Authorization": f"Bearer {pair['device_token']}"}

        def _event(kind: str, payload: dict, timestamp: str, prev: str) -> dict:
            return {
                "timestamp": timestamp,
                "kind": kind,
                "payload": payload,
                "prev_hash": prev,
                "hash": hash_event(
                    timestamp, kind, canonical_payload(payload), prev
                ),
            }

        def _push(events: list[dict], last_device_event_id: int) -> None:
            response = client.post(
                "/ingest/push",
                json={
                    "events": events,
                    "last_device_event_id": last_device_event_id,
                },
                headers=token_headers,
            )
            assert response.status_code == 200

        # A device switched on and off: mirrored, verified - and zero
        # events mirrored on the dashboard.
        start = _event(
            "recording_start", {}, "2025-06-01T10:00:00+00:00", GENESIS_HASH
        )
        stop = _event(
            "recording_stop", {}, "2025-06-01T10:05:00+00:00", start["hash"]
        )
        _push([start, stop], 2)
        integrity = client.get(
            "/api/integrity",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        assert integrity["verified"] is True
        assert integrity["event_count"] == 0
        assert integrity["head_hash"] == stop["hash"]

        # A bark counts; the session around it still does not.
        start2 = _event(
            "recording_start", {}, "2025-06-01T11:00:00+00:00", stop["hash"]
        )
        bark = _event(
            "bark",
            {"seconds": 5, "day": "2025-06-01"},
            "2025-06-01T11:01:00+00:00",
            start2["hash"],
        )
        stop2 = _event(
            "recording_stop", {}, "2025-06-01T11:05:00+00:00", bark["hash"]
        )
        _push([start2, bark, stop2], 5)
        integrity = client.get(
            "/api/integrity",
            params={"device_id": pair["device"]["id"]},
            headers=pair["headers"],
        ).json()
        assert integrity["verified"] is True
        assert integrity["event_count"] == 1

    def test_cross_user_isolation(self, client: TestClient) -> None:
        pair = _pair(client, "owner@example.com")
        other_headers = _auth_headers(client, "other@example.com")
        response = client.get(
            "/api/integrity",
            params={"device_id": pair["device"]["id"]},
            headers=other_headers,
        )
        assert response.status_code == 404


class TestMultiDevice:
    """The dashboard aggregates over one OR many devices (device_id
    repeated in the query); a single device_id keeps the old contract."""

    def _two_devices(self, client: TestClient) -> dict:
        """Two paired devices, each with its own 2-event chain.

        Two devices for one user is owner-tier usage: the operator
        sets the role directly in the database so creation is allowed.
        """
        headers = _auth_headers(client)
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        connection.execute(
            "UPDATE users SET role = 'owner' WHERE email = 'user@example.com'"
        )
        connection.commit()
        connection.close()
        devices = []
        for name in ("Garden", "Living room"):
            response = client.post(
                "/devices", json={"name": name}, headers=headers
            )
            assert response.status_code == 201
            devices.append(response.json())
        tokens = []
        for device in devices:
            pair = client.post(
                "/devices/pair",
                json={
                    "pairing_code": device["pairing_code"],
                    "device_uid": f"multi-{device['id']}",
                },
            )
            assert pair.status_code == 200
            tokens.append({"Authorization": f"Bearer {pair.json()['device_token']}"})
        # Same chain shape on both devices: 5s on 06-01, 10s on 06-02.
        for token_headers in tokens:
            response = client.post(
                "/ingest/push",
                json={"events": _make_chain(2), "last_device_event_id": 2},
                headers=token_headers,
            )
            assert response.status_code == 200
        return {
            "headers": headers,
            "ids": [d["id"] for d in devices],
            "names": [d["name"] for d in devices],
        }

    def test_days_aggregate_across_devices(self, client: TestClient) -> None:
        fixture = self._two_devices(client)
        days = client.get(
            "/api/days",
            params={"device_id": fixture["ids"]},
            headers=fixture["headers"],
        ).json()
        # 5+5 on the first day, 10+10 on the second: summed.
        assert days == {"2025-06-01": 10, "2025-06-02": 20}

    def test_days_single_device_unchanged(self, client: TestClient) -> None:
        fixture = self._two_devices(client)
        days = client.get(
            "/api/days",
            params={"device_id": fixture["ids"][0]},
            headers=fixture["headers"],
        ).json()
        assert days == {"2025-06-01": 5, "2025-06-02": 10}

    def test_integrity_aggregates(self, client: TestClient) -> None:
        fixture = self._two_devices(client)
        integrity = client.get(
            "/api/integrity",
            params={"device_id": fixture["ids"]},
            headers=fixture["headers"],
        ).json()
        assert integrity["verified"] is True
        assert integrity["event_count"] == 4  # 2 per device
        assert integrity["head_hash"] is not None

    def test_integrity_flags_any_broken_chain(self, client: TestClient) -> None:
        """One tampered chain poisons the aggregate verdict."""
        fixture = self._two_devices(client)
        connection = sqlite3.connect(
            os.environ["BARK_CLOUD_DATABASE_PATH"]
        )
        connection.execute(
            "UPDATE events SET payload = ? WHERE device_id = ?",
            (
                canonical_payload({"seconds": 999, "day": "2025-06-01"}),
                fixture["ids"][1],
            ),
        )
        connection.commit()
        connection.close()
        integrity = client.get(
            "/api/integrity",
            params={"device_id": fixture["ids"]},
            headers=fixture["headers"],
        ).json()
        assert integrity["verified"] is False

    def test_unknown_device_in_list_404s(self, client: TestClient) -> None:
        fixture = self._two_devices(client)
        response = client.get(
            "/api/days",
            params={"device_id": [fixture["ids"][0], 99999]},
            headers=fixture["headers"],
        )
        assert response.status_code == 404

    def test_cross_user_isolation_in_list(self, client: TestClient) -> None:
        fixture = self._two_devices(client)
        other_headers = _auth_headers(client, "other@example.com")
        response = client.get(
            "/api/days",
            params={"device_id": fixture["ids"]},
            headers=other_headers,
        )
        assert response.status_code == 404
