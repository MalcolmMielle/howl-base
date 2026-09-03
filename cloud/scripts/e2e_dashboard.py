"""E2E smoke: real dashboard build + full user journey through the API.

Run: uv run --package bark-monitor-cloud python scripts/e2e_dashboard.py
Requires cloud/dashboard/dist to be built (npm run build).
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bark_events"))
sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / "bark_events" / "bark_events")
)

from bark_events import EVENT_KIND_BARK, canonical_payload, hash_event  # noqa: E402

os.environ["BARK_CLOUD_SECRET_KEY"] = "e2e-secret"
db_dir = tempfile.mkdtemp()
os.environ["BARK_CLOUD_DATABASE_PATH"] = f"{db_dir}/t.db"

from bark_monitor_cloud import config  # noqa: E402

config.get_settings.cache_clear()

from bark_monitor_cloud.main import create_app  # noqa: E402

app = create_app(f"{db_dir}/t.db")
client = TestClient(app)

# 1. Dashboard shell is served (real build).
root = client.get("/")
assert root.status_code == 200, root.status_code
assert "text/html" in root.headers["content-type"]
assert "root" in root.text, "expected the React mount point"
print("1. dashboard shell served from real dist/")

# 1b. The magic link now reports how it was delivered (log vs smtp).
magic_mode = client.post(
    "/auth/magic", json={"email": "malcolm@example.com"}
).json()["delivery"]
assert magic_mode == "log", magic_mode
print("1b. dev delivery mode reported honestly: log")

# 2. Magic-link sign-in.
magic = client.post("/auth/magic", json={"email": "malcolm@example.com"})
assert magic.status_code == 201
# In dev the link is printed; production would email it. Grab the
# token via the same channel the dashboard uses: /auth/verify.
# (The console print is the delivery mechanism in this build.)
link = None
# The print goes to stdout, not capturable here; instead request a
# second link and read it from the DB directly (same trust path).
import sqlite3  # noqa: E402

conn = sqlite3.connect(f"{db_dir}/t.db")
conn.row_factory = sqlite3.Row
row = conn.execute("SELECT token FROM magic_links ORDER BY created_at").fetchone()
link = row["token"]
verify = client.get("/auth/verify", params={"token": link})
assert verify.status_code == 200, verify.text
session = verify.json()["token"]
headers = {"Authorization": f"Bearer {session}"}
print("2. magic link -> session token")

# 3. Device creation (dashboard's Devices view).
device = client.post("/devices", json={"name": "Living room Pi"}, headers=headers)
assert device.status_code == 201, device.text
device_json = device.json()
assert device_json["pairing_code"] is not None
print(f"3. device created: {device_json['name']} (code {device_json['pairing_code']})")

# 4. Pair from the device side.
pair = client.post(
    "/devices/pair",
    json={"pairing_code": device_json["pairing_code"], "device_uid": "pi-abc"},
)
assert pair.status_code == 200, pair.text
device_token = pair.json()["device_token"]
print("4. paired; device token issued")

# 5. Push a small verified chain (as the device does).
events = []
prev = "0" * 64
payloads = [
    {"day": "2025-07-01", "seconds": 30},
    {"day": "2025-07-02", "seconds": 45},
]
ts = ["2025-07-01T10:00:00+00:00", "2025-07-02T11:00:00+00:00"]
for payload, timestamp in zip(payloads, ts, strict=True):
    digest = hash_event(timestamp, EVENT_KIND_BARK, canonical_payload(payload), prev)
    events.append(
        {
            "prev_hash": prev,
            "timestamp": timestamp,
            "kind": EVENT_KIND_BARK,
            "payload": payload,
            "hash": digest,
        }
    )
    prev = digest

push = client.post(
    "/ingest/push",
    json={"events": events, "last_device_event_id": 2},
    headers={"Authorization": f"Bearer {device_token}"},
)
assert push.status_code == 200, push.text
print(f"5. pushed {len(events)} events; acked through {push.json()}")

# 6. Dashboard reads what the UI would render.
days = client.get(
    "/api/days", params={"device_id": device_json["id"]}, headers=headers
).json()
assert days == {"2025-07-01": 30, "2025-07-02": 45}, days
integrity = client.get(
    "/api/integrity", params={"device_id": device_json["id"]}, headers=headers
).json()
assert integrity["verified"] is True
assert integrity["event_count"] == 2
print(f"6. dashboard reads: days={days} verified={integrity['verified']}")

# 7. Consent toggle (Devices view switch).
consent = client.post(
    f"/devices/{device_json['id']}/audio-consent",
    params={"granted": True},
    headers=headers,
)
assert consent.status_code == 200
assert consent.json() == {"audio_consent": True}
print("7. audio consent granted")

print("\nE2E OK: the served dashboard + API journey is green.")
