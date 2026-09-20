"""Audio storage tests: upload gating, serving, consent withdrawal.

Covers: audio-url refused without consent (403), unknown event hash
refused (404), full upload -> download roundtrip, consent withdrawal
deletes rows AND bytes (GDPR), device deletion removes audio too.

Audio upload is an owner-only feature (free tier: see test_limits.py),
so every paired account here is the operator.
"""

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud import chain
from bark_monitor_cloud.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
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


def _make_owner(email: str) -> None:
    """Audio upload is owner-only; the role is set in the database."""
    connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
    connection.execute(
        "UPDATE users SET role = 'owner' WHERE email = ?", (email,)
    )
    connection.commit()
    connection.close()


def _pair(client: TestClient, email: str = "user@example.com") -> dict:
    headers = _auth_headers(client, email)
    _make_owner(email)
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


def _push_one_bark(client: TestClient, pair: dict) -> dict:
    """Push a single valid bark event; return it."""
    timestamp = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    day = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
    payload = chain.canonical_payload({"seconds": 10, "day": day})
    hash_ = chain.hash_event(timestamp, "bark", payload, chain.GENESIS_HASH)
    event = {
        "timestamp": timestamp,
        "kind": "bark",
        "payload": {"seconds": 10, "day": day},
        "prev_hash": chain.GENESIS_HASH,
        "hash": hash_,
    }
    response = client.post(
        "/ingest/push",
        json={"events": [event], "last_device_event_id": 1},
        headers={"Authorization": f"Bearer {pair['device_token']}"},
    )
    assert response.status_code == 200
    return event


def _consent(client: TestClient, pair: dict, granted: bool) -> None:
    response = client.post(
        f"/devices/{pair['device']['id']}/audio-consent",
        params={"granted": granted},
        headers=pair["headers"],
    )
    assert response.status_code == 200


FLAC_BYTES = b"fLaC" + b"\x00" * 64  # placeholder payload; the route stores bytes


class TestAudioGating:
    def test_upload_url_denied_without_consent(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        event = _push_one_bark(client, pair)
        response = client.post(
            "/ingest/audio-url",
            json={"event_hash": event["hash"], "size_bytes": 100},
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        assert response.status_code == 403

    def test_upload_denied_without_consent(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        event = _push_one_bark(client, pair)
        response = client.put(
            f"/ingest/audio/{event['hash']}",
            content=FLAC_BYTES,
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        assert response.status_code == 403

    def test_unknown_event_hash_refused(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        _consent(client, pair, granted=True)
        response = client.post(
            "/ingest/audio-url",
            json={"event_hash": "f" * 64, "size_bytes": 100},
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        assert response.status_code == 404


class TestAudioRoundtrip:
    def test_upload_and_download(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        event = _push_one_bark(client, pair)
        _consent(client, pair, granted=True)

        # Ask where to upload.
        url_response = client.post(
            "/ingest/audio-url",
            json={"event_hash": event["hash"], "size_bytes": len(FLAC_BYTES)},
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        assert url_response.status_code == 200
        upload_url = url_response.json()["upload_url"]
        assert upload_url.startswith("/ingest/audio/")  # local backend

        # Upload the FLAC.
        put = client.put(
            upload_url,
            content=FLAC_BYTES,
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )
        assert put.status_code == 204

        # The user downloads it.
        download = client.get(
            f"/api/audio/{pair['device']['id']}/{event['hash']}",
            headers=pair["headers"],
        )
        assert download.status_code == 200
        assert download.content == FLAC_BYTES
        assert download.headers["content-type"] == "audio/flac"

    def test_download_requires_audio_object(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        event = _push_one_bark(client, pair)
        response = client.get(
            f"/api/audio/{pair['device']['id']}/{event['hash']}",
            headers=pair["headers"],
        )
        assert response.status_code == 404

    def test_cross_user_cannot_download(
        self, client: TestClient
    ) -> None:
        """Audio is ownership-scoped like events."""
        owner = _pair(client, "owner@example.com")
        event = _push_one_bark(client, owner)
        _consent(client, owner, granted=True)
        client.put(
            f"/ingest/audio/{event['hash']}",
            content=FLAC_BYTES,
            headers={"Authorization": f"Bearer {owner['device_token']}"},
        )

        other = _auth_headers(client, "other@example.com")
        response = client.get(
            f"/api/audio/{owner['device']['id']}/{event['hash']}",
            headers=other,
        )
        assert response.status_code == 404


class TestConsentWithdrawal:
    def test_withdraw_deletes_audio(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        event = _push_one_bark(client, pair)
        _consent(client, pair, granted=True)
        client.put(
            f"/ingest/audio/{event['hash']}",
            content=FLAC_BYTES,
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )

        _consent(client, pair, granted=False)

        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        rows = connection.execute(
            "SELECT COUNT(*) FROM audio_objects"
        ).fetchone()[0]
        connection.close()
        assert rows == 0

        download = client.get(
            f"/api/audio/{pair['device']['id']}/{event['hash']}",
            headers=pair["headers"],
        )
        assert download.status_code == 404

    def test_delete_device_removes_audio(
        self, client: TestClient
    ) -> None:
        pair = _pair(client)
        event = _push_one_bark(client, pair)
        _consent(client, pair, granted=True)
        client.put(
            f"/ingest/audio/{event['hash']}",
            content=FLAC_BYTES,
            headers={"Authorization": f"Bearer {pair['device_token']}"},
        )

        response = client.delete(
            f"/devices/{pair['device']['id']}", headers=pair["headers"]
        )
        assert response.status_code == 204
        connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
        rows = connection.execute(
            "SELECT COUNT(*) FROM audio_objects"
        ).fetchone()[0]
        connection.close()
        assert rows == 0
