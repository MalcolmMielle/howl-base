"""Seed demo data into a running cloud server (dev only).

Creates (or reuses) the user, wipes their devices, then pushes three
weeks of realistic events through the real ingest path — the same
hash-chained, server-verified flow a Raspberry Pi uses — so the
dashboard shows honest numbers: day totals, activity feed, and a
verified chain.

Usage:
    uv run --package bark-monitor-cloud \
        python bark_monitor_cloud/bark_monitor_cloud/scripts/seed_demo_data.py \
        [--server http://127.0.0.1:8000] [--email test@bark.com]
        [--db bark_monitor_cloud.db]

The magic-link token is read from the server's SQLite file (the dev
delivery mode prints it to the server log, which this process can't
see). Afterwards, sign in from the dashboard with the same email and
grab the fresh link from the server terminal.
"""

import argparse
import json
import random
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from bark_events import (
    EVENT_KIND_ACTIVITY,
    EVENT_KIND_BARK,
    GENESIS_HASH,
    canonical_payload,
    hash_event,
)

ACTIVITY_LABELS = ["barking", "howling", "whining", "playing", "moving around"]


def call(
    base: str,
    method: str,
    path: str,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict | list]:
    request = urllib.request.Request(base + path, method=method)
    request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(request, data) as response:
            text = response.read().decode() or "{}"
            return response.status, json.loads(text)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "{}")


def magic_token_from_db(db_path: str, email: str) -> str:
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute(
            "SELECT token FROM magic_links WHERE email = ?"
            " ORDER BY created_at DESC LIMIT 1",
            (email,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise SystemExit(
            f"no magic link for {email} in {db_path} — is the server"
            " using this DB?"
        )
    return row[0]


def build_events(days: int = 21) -> list[dict]:
    """Three weeks of device-style events, deterministic (seed fixed)."""
    rng = random.Random(42)
    events: list[dict] = []
    prev = GENESIS_HASH
    now = datetime.now().astimezone()

    for offset in range(days - 1, -1, -1):
        day = now - timedelta(days=offset)
        date_key = day.strftime("%Y-%m-%d")
        # Quiet days: roughly one in six has no barking at all, so the
        # history chart shows honest gaps.
        if rng.random() < 0.16 and offset != 0:
            continue
        for _ in range(rng.randint(1, 3)):
            at = day.replace(
                hour=rng.randint(7, 21),
                minute=rng.randint(0, 59),
                second=0,
                microsecond=0,
            )
            payload = {
                "day": date_key,
                "seconds": rng.choice([12, 20, 35, 45, 60, 90, 120, 180]),
            }
            events.append(
                _event(at.isoformat(), EVENT_KIND_BARK, payload, prev)
            )
            prev = events[-1]["hash"]
        # Occasional activity entry for the feed.
        if rng.random() < 0.4:
            at = day.replace(
                hour=rng.randint(9, 20),
                minute=rng.randint(0, 59),
                second=0,
                microsecond=0,
            )
            payload = {
                "label": rng.choice(ACTIVITY_LABELS),
                "seconds": rng.choice([30, 60, 90]),
                "audio_path": "",
            }
            events.append(
                _event(at.isoformat(), EVENT_KIND_ACTIVITY, payload, prev)
            )
            prev = events[-1]["hash"]

    # Today always has some barking so the Today view is non-empty.
    if not any(
        e["payload"].get("day") == now.strftime("%Y-%m-%d")
        for e in events
        if e["kind"] == EVENT_KIND_BARK
    ):
        at = now.replace(hour=max(now.hour - 1, 0), minute=17, second=0, microsecond=0)
        payload = {"day": now.strftime("%Y-%m-%d"), "seconds": 75}
        events.append(_event(at.isoformat(), EVENT_KIND_BARK, payload, prev))
        prev = events[-1]["hash"]

    return events


def _event(
    timestamp: str, kind: str, payload: dict, prev: str
) -> dict:
    canonical = canonical_payload(payload)
    return {
        "timestamp": timestamp,
        "kind": kind,
        "payload": payload,
        "prev_hash": prev,
        "hash": hash_event(timestamp, kind, canonical, prev),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default="test@bark.com")
    parser.add_argument("--db", default="bark_monitor_cloud.db")
    parser.add_argument("--device-name", default="Living room Pi")
    args = parser.parse_args()

    base = args.server.rstrip("/")
    print(f"seeding {args.email} on {base}")

    # 1. Magic link -> session (token read from the dev DB).
    status, _ = call(base, "POST", "/auth/magic", {"email": args.email})
    if status != 201:
        raise SystemExit(f"/auth/magic -> {status}")
    token = magic_token_from_db(args.db, args.email)
    status, session = call(base, "GET", f"/auth/verify?token={token}")
    if status != 200:
        raise SystemExit(f"/auth/verify -> {status}")
    auth = {"Authorization": f"Bearer {session['token']}"}
    print("1. signed in via the real magic-link flow")

    # The demo seeds three weeks of history; free-tier retention would
    # prune the mirror to 3 days on the first push. The demo account is
    # therefore the owner — the role set directly in the database,
    # which is the only way it can ever change.
    connection = sqlite3.connect(args.db)
    connection.execute("UPDATE users SET role = 'owner' WHERE email = ?", (args.email,))
    connection.commit()
    connection.close()
    print("   account is the owner (unlimited history)")

    # 2. Fresh start: delete any existing devices (cascades to events).
    status, devices = call(base, "GET", "/devices", headers=auth)
    if status != 200:
        raise SystemExit(f"/devices -> {status}")
    for device in devices:
        status, _ = call(base, "DELETE", f"/devices/{device['id']}", headers=auth)
        if status != 204:
            raise SystemExit(f"delete device {device['id']} -> {status}")
    print(f"2. cleared {len(devices)} existing device(s)")

    # 3. Create + pair a device, exactly like the CLI does.
    status, device = call(
        base, "POST", "/devices", {"name": args.device_name}, headers=auth
    )
    if status != 201:
        raise SystemExit(f"/devices -> {status}")
    status, paired = call(
        base,
        "POST",
        "/devices/pair",
        {
            "pairing_code": device["pairing_code"],
            "device_uid": f"demo-{args.email}-pi",
        },
    )
    if status != 200:
        raise SystemExit(f"/devices/pair -> {status}")
    device_auth = {"Authorization": f"Bearer {paired['device_token']}"}
    print(f"3. device '{args.device_name}' created and paired")

    # 4. Push the demo chain through the verified ingest path.
    events = build_events()
    status, pushed = call(
        base,
        "POST",
        "/ingest/push",
        {"events": events, "last_device_event_id": len(events)},
        headers=device_auth,
    )
    if status != 200:
        raise SystemExit(f"/ingest/push -> {status}: {pushed}")
    print(
        f"4. pushed {len(events)} events"
        f" ({pushed['accepted']} accepted, {pushed['duplicate']} dup)"
    )

    # 5. Read back what the dashboard will show.
    device_id = device["id"]
    _, days_data = call(
        base, "GET", f"/api/days?device_id={device_id}", headers=auth
    )
    _, integrity = call(
        base, "GET", f"/api/integrity?device_id={device_id}", headers=auth
    )
    _, feed = call(
        base,
        "GET",
        f"/api/activities?device_id={device_id}&limit=5",
        headers=auth,
    )
    total = sum(int(d) for d in days_data.values())
    print(
        f"5. dashboard sees: {len(days_data)} day(s), {total}s total,"
        f" chain verified={integrity['verified']}"
        f" ({integrity['event_count']} events)"
    )
    print("   recent activity feed:")
    for item in feed:
        print(
            f"     {item['timestamp'][:16]}  {item['label']}"
            f" ({item['seconds']}s)"
        )
    print(
        "\nDone. Sign in from the dashboard with this email and the"
        " fresh link in the server terminal."
    )


if __name__ == "__main__":
    main()
