"""Regression test for the shared-connection thread race (500s).

The dashboard fires days/activities/integrity in parallel; FastAPI runs
sync endpoints in a threadpool. With one shared sqlite3.Connection and
no serialization, interleaved executes on that connection corrupt
cursor state — the user saw `sqlite3.InterfaceError: bad parameter or
other API misuse` on /api/integrity and a phantom 404 on
/api/activities, intermittently.

This test hammers the read endpoints from several threads through
TestClient (which runs sync endpoints in the real threadpool) and
fails if any response is not 200.
"""

from __future__ import annotations

import concurrent.futures
import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from bark_events import (
    EVENT_KIND_ACTIVITY,
    EVENT_KIND_BARK,
    GENESIS_HASH,
    canonical_payload,
    hash_event,
)
from bark_monitor_cloud.main import create_app


def _seed_device_with_events(db: str, client: TestClient) -> dict[str, Any]:
    """Sign in, create+pair a device, push a small valid chain."""
    r = client.post("/auth/magic", json={"email": "race@example.com"})
    assert r.status_code == 201, r.text
    conn = sqlite3.connect(db)
    row = conn.execute(
        "SELECT token FROM magic_links ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    conn.close()
    r = client.get(f"/auth/verify?token={row[0]}")
    assert r.status_code == 200, r.text
    headers = {"Authorization": f"Bearer {r.json()['token']}"}

    r = client.post("/devices", json={"name": "race pi"}, headers=headers)
    assert r.status_code == 201, r.text
    dev = r.json()
    r = client.post(
        "/devices/pair",
        json={"pairing_code": dev["pairing_code"], "device_uid": "race-uid"},
    )
    assert r.status_code == 200, r.text
    device_token = r.json()["device_token"]

    prev = GENESIS_HASH
    events: list[dict[str, Any]] = []
    for i in range(6):
        if i % 2 == 0:
            payload: dict[str, Any] = {"day": "2026-09-04", "seconds": 30 + i}
            kind = EVENT_KIND_BARK
        else:
            payload = {"label": "whining", "seconds": 30, "audio_path": ""}
            kind = EVENT_KIND_ACTIVITY
        timestamp = f"2026-09-04T12:{i:02d}:00.000000+00:00"
        h = hash_event(timestamp, kind, canonical_payload(payload), prev)
        events.append(
            {
                "timestamp": timestamp,
                "kind": kind,
                "payload": payload,
                "prev_hash": prev,
                "hash": h,
            }
        )
        prev = h

    r = client.post(
        "/ingest/push",
        json={"events": events},
        headers={"Authorization": f"Bearer {device_token}"},
    )
    assert r.status_code == 200, r.text
    return {"headers": headers, "device_id": dev["id"]}


def test_parallel_dashboard_reads_never_500(tmp_path: Path) -> None:
    db = str(tmp_path / "race.db")
    app = create_app(db)
    client = TestClient(app)
    ctx = _seed_device_with_events(db, client)

    paths = [
        f"/api/days?device_id={ctx['device_id']}",
        f"/api/activities?device_id={ctx['device_id']}",
        f"/api/integrity?device_id={ctx['device_id']}",
    ]

    errors: list[str] = []

    def hammer() -> list[str]:
        c = TestClient(app)
        local: list[str] = []
        for _ in range(30):
            for path in paths:
                rr = c.get(path, headers=ctx["headers"])
                if rr.status_code != 200:
                    local.append(f"{path} -> {rr.status_code} {rr.text[:120]}")
        return local

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(hammer) for _ in range(4)]
        for f in concurrent.futures.as_completed(futures):
            errors.extend(f.result())

    assert errors == [], (
        f"{len(errors)} request(s) failed under parallel load "
        f"(shared-connection race):\n" + "\n".join(errors[:5])
    )
