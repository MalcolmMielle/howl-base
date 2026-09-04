"""Read API for the dashboard: day aggregates, activity feed, chain status.

Day totals are *derived from the verified events*, not mirrored: bark
payloads carry the device-local day key, and both sides derive totals
with the same shared code (``bark_events.day_totals_from_events``).
Dashboard numbers are therefore recomputable from the chain — the
property the evidence PDF in Phase 2d will rely on.

Every endpoint accepts one or more `device_id` query params: the
dashboard aggregates across the selected devices (All = every device).
A single `device_id` behaves exactly as before — one device, same
numbers — so existing callers (device CLI, e2e, seed) are unaffected.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from bark_monitor_cloud import chain
from bark_monitor_cloud.deps import get_current_user, get_db

router = APIRouter(prefix="/api", tags=["dashboard"])


def _own_devices(
    connection: Any, user_id: int, device_ids: list[int]
) -> list[dict[str, Any]]:
    """Resolve and ownership-check the requested devices (404 if any)."""
    devices: list[dict[str, Any]] = []
    for device_id in device_ids:
        row = connection.execute(
            "SELECT * FROM devices WHERE id = ? AND user_id = ?",
            (device_id, user_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="no such device")
        devices.append(dict(row))
    return devices


def _device_events(
    connection: Any, device_id: int, kinds: list[str] | None = None
) -> list[dict[str, Any]]:
    rows: list[Any] = []
    if kinds is None:
        rows = connection.execute(
            "SELECT timestamp, kind, payload, prev_hash, hash FROM events"
            " WHERE device_id = ? ORDER BY id ASC",
            (device_id,),
        ).fetchall()
    else:
        placeholders = ", ".join("?" for _ in kinds)
        rows = connection.execute(
            f"SELECT timestamp, kind, payload, prev_hash, hash FROM events"
            f" WHERE device_id = ? AND kind IN ({placeholders}) ORDER BY id ASC",
            (device_id, *kinds),
        ).fetchall()
    return [dict(row) for row in rows]


@router.get("/days")
def days(
    device_ids: list[int] = Query(alias="device_id"),
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> dict[str, int]:
    devices = _own_devices(connection, user["id"], device_ids)
    totals: dict[str, int] = {}
    for device in devices:
        events = _device_events(connection, device["id"], kinds=["bark"])
        for day, seconds in chain.day_totals_from_events(events).items():
            totals[day] = totals.get(day, 0) + seconds
    return totals


@router.get("/activities")
def activities(
    device_ids: list[int] = Query(alias="device_id"),
    limit: int = 50,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> list[dict[str, Any]]:
    devices = _own_devices(connection, user["id"], device_ids)
    out: list[dict[str, Any]] = []
    for device in devices:
        rows = connection.execute(
            "SELECT timestamp, payload FROM events WHERE device_id = ?"
            " AND kind = 'activity' ORDER BY id DESC",
            (device["id"],),
        ).fetchall()
        for row in rows:
            payload = json.loads(row["payload"])
            out.append(
                {
                    "timestamp": row["timestamp"],
                    "label": payload.get("label", ""),
                    "seconds": payload.get("seconds", 0),
                    "audio_path": payload.get("audio_path", ""),
                }
            )
    out.sort(key=lambda a: a["timestamp"], reverse=True)
    return out[:limit]


@router.get("/integrity")
def integrity(
    device_ids: list[int] = Query(alias="device_id"),
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> dict[str, Any]:
    """Chain verification status, aggregated over the selected devices."""
    devices = _own_devices(connection, user["id"], device_ids)
    verified = True
    event_count = 0
    head_hash: str | None = None
    for device in devices:
        events = _device_events(connection, device["id"])
        event_count += len(events)
        if not chain.verify_chain(events):
            verified = False
        if events:
            head_hash = events[-1]["hash"]
    return {
        "verified": verified,
        "event_count": event_count,
        "head_hash": head_hash,
    }
