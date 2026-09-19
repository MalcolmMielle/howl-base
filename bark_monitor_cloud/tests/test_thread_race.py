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

import concurrent.futures
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import patch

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
    return {
        "headers": headers,
        "device_id": dev["id"],
        "device_token": device_token,
    }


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


def test_failed_request_releases_the_write_lock(tmp_path: Path) -> None:
    """Regression: writers failed with `database is locked` (500s on
    /devices/pair and the commands long-poll) while a device polled.

    A request that died between execute() and commit() used to leave
    its write transaction open on a pooled thread's connection,
    holding the SQLite write lock until that thread happened to
    serve another request. The get_db dependency now rolls back on
    request teardown, so a crashed request cannot wedge the database.
    """
    db = str(tmp_path / "leak.db")
    app = create_app(db)
    # Let the crashing endpoint return its 500 instead of raising
    # through TestClient — the point is what the server does after.
    client = TestClient(app, raise_server_exceptions=False)
    ctx = _seed_device_with_events(db, client)
    device_headers = {"Authorization": f"Bearer {ctx['device_token']}"}

    # A long-poll whose helper dies mid-transaction: it wrote rows on
    # the request's connection, then raised before committing — the
    # generic shape of the leak (the original report was last_seen's
    # UPDATE left open when fetch_commands failed).
    device_id = ctx["device_id"]

    def write_then_die(connection: Any, *args: Any, **kwargs: Any) -> list[str]:
        connection.execute(
            "UPDATE devices SET location = 'mid-write' WHERE id = ?",
            (device_id,),
        )
        raise sqlite3.OperationalError("boom")

    with patch(
        "bark_monitor_cloud.matrix_store.fetch_commands",
        side_effect=write_then_die,
    ):
        response = client.get("/devices/commands?wait=0", headers=device_headers)
    assert response.status_code == 500

    # A writer on a *different* connection (this test thread has its
    # own) must succeed immediately. Before the teardown rollback it
    # blocked on the leaked write lock until the busy timeout raised
    # `database is locked`.
    facade = app.state.db
    facade.execute(
        "UPDATE devices SET location = 'here' WHERE id = ?",
        (ctx["device_id"],),
    )
    facade.commit()
