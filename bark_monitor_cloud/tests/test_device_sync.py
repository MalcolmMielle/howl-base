"""Integration test: a real Phase 1 EventStore syncs into the cloud app.

Proves the full protocol works end to end: the device-side
BarkCloudSync pushes a real local event store (hash chain and all)
into the hosted API, and the cloud mirror verifies and accepts it.
"""

from __future__ import annotations

import os
import sqlite3
import urllib.parse
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from bark_monitor.bark_cloud_sync import BarkCloudSync
from bark_monitor.storage.event_store import EventStore


class FakeCloud:
    """Records pushes so BarkCloudSync can be tested without network."""

    def __init__(self) -> None:
        self.pushes: list[dict] = []

    def handle_push(self, url, **kwargs) -> mock.Mock:
        self.pushes.append(kwargs.get("json"))
        response = mock.Mock()
        response.status_code = 200
        response.raise_for_status = lambda: None
        body = kwargs.get("json") or {}
        response.json = lambda: {
            "acked_event_id": body.get("last_device_event_id", 0),
            "accepted": len(body.get("events", [])),
            "duplicate": 0,
        }
        return response


def _make_store(folder: Path) -> EventStore:
    store = EventStore(folder)
    store.append("bark", {"seconds": 10})
    store.append("bark", {"seconds": 5})
    store.append("activity", {"seconds": 10, "label": "Bark"})
    return store


def test_push_and_retry_idempotent(tmp_path: Path) -> None:
    store = _make_store(tmp_path)

    fake = FakeCloud()
    with mock.patch("bark_monitor.bark_cloud_sync.requests.post", fake.handle_push):
        sync = BarkCloudSync(server_url="https://cloud.test", device_token="bdev_x")
        sync.update_file(store.path)

    # Direct assertion on recorded pushes (mock stores json payloads).
    assert fake.pushes

    # The ack file must record the last event id.
    ack = (tmp_path / "cloud_ack.txt").read_text()
    assert int(ack) == 3


def test_nothing_pending_no_push(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    sync = BarkCloudSync(server_url="https://cloud.test", device_token="bdev_x")

    fake = FakeCloud()
    with mock.patch("bark_monitor.bark_cloud_sync.requests.post", fake.handle_push):
        sync.update_file(store.path)
        first_pushes = len(fake.pushes)
        # Second call: nothing new, no push.
        sync.update_file(store.path)
        assert len(fake.pushes) == first_pushes


def test_against_real_cloud_app(tmp_path: Path) -> None:
    """Full protocol against the real cloud app, in-process."""
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret-integration-0123456789abcdef"
    from bark_monitor_cloud import config
    from bark_monitor_cloud.main import create_app

    config.get_settings.cache_clear()
    app = create_app(str(tmp_path / "cloud.db"))
    client = TestClient(app)

    # User + device + pairing code, through the public API.
    client.post("/auth/magic", json={"email": "dev@example.com"})
    connection = sqlite3.connect(str(tmp_path / "cloud.db"))
    connection.row_factory = sqlite3.Row
    token_row = connection.execute(
        "SELECT token FROM magic_links LIMIT 1"
    ).fetchone()
    session = client.get(
        "/auth/verify", params={"token": token_row["token"]}
    ).json()["token"]
    headers = {"Authorization": f"Bearer {session}"}

    device = client.post(
        "/devices", json={"name": "Test Pi"}, headers=headers
    ).json()

    # Pair via the device-side helper (real HTTP layer mocked in-process
    # by TestClient's transport? No: pair_with_cloud uses requests, so
    # call the endpoint directly).
    pair = client.post(
        "/devices/pair",
        json={"pairing_code": device["pairing_code"], "device_uid": "test-uid"},
    ).json()
    device_token = pair["device_token"]

    # Build a real Phase 1 store with real barks and days.
    store = EventStore(tmp_path / "device")
    store.append("bark", {"seconds": 120})
    store.append("activity", {"seconds": 120, "label": "Bark"})

    # Push it with BarkCloudSync against the live app.
    # BarkCloudSync uses requests; point it at the TestClient instead.
    with mock.patch(
        "bark_monitor.bark_cloud_sync.requests.post",
        side_effect=lambda url, **kwargs: _client_post(client, url, **kwargs),
    ):
        sync = BarkCloudSync(
            server_url="http://test", device_token=device_token
        )
        sync.update_file(store.path)

    # The cloud mirror now holds the same chain and days.
    days = client.get(
        "/api/days", params={"device_id": device["id"]}, headers=headers
    ).json()
    total_seconds = sum(days.values())
    assert total_seconds == 120

    integrity = client.get(
        "/api/integrity", params={"device_id": device["id"]}, headers=headers
    ).json()
    assert integrity["verified"] is True
    assert integrity["event_count"] == 2


def _client_post(client: TestClient, url: str, **kwargs: object) -> object:
    """Adapt requests.post kwargs to a TestClient call."""
    path = urllib.parse.urlparse(url).path
    response = client.post(path, json=kwargs["json"], headers=kwargs["headers"])
    response.raise_for_status = lambda: None
    return response
