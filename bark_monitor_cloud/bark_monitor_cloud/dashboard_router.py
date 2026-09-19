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

Chain verification is anchor-aware: for a device whose free-tier
retention pruned old events, the retained chain verifies starting at
the retention anchor (see retention.py) instead of true genesis.
"""

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from bark_monitor_cloud import chain, retention, tiers
from bark_monitor_cloud.audio import LocalAudioStorage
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
    """Events with the payload decoded (day totals, feeds)."""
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


def _raw_events(connection: Any, device_id: int) -> list[dict[str, Any]]:
    """Events in the raw string form verification uses (payload is the
    canonical JSON text, exactly what was hashed)."""
    rows = connection.execute(
        "SELECT timestamp, kind, payload, prev_hash, hash FROM events"
        " WHERE device_id = ? ORDER BY id ASC",
        (device_id,),
    ).fetchall()
    return [dict(row) for row in rows]


@router.get("/me")
def me(
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> dict[str, Any]:
    """The signed-in user: email + tier + limits. The dashboard badge
    and every gating message read from here."""
    limits = tiers.user_limits(connection, user)
    return {
        "email": user["email"],
        "tier": limits.tier,
        "max_devices": limits.max_devices,
        "history_days": limits.history_days,
        "pdfs_per_month": limits.pdfs_per_month,
        "pdfs_used_this_month": tiers.pdfs_used_this_month(connection, user["id"]),
    }


@router.get("/audio/{device_id}/{event_hash}")
def audio_download(
    device_id: int,
    event_hash: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> Response:
    """Stream one stored recording (local backend) or redirect to a
    presigned R2 URL. Ownership-checked via the device."""
    device = connection.execute(
        "SELECT id FROM devices WHERE id = ? AND user_id = ?",
        (device_id, user["id"]),
    ).fetchone()
    if device is None:
        raise HTTPException(status_code=404, detail="no such device")
    row = connection.execute(
        "SELECT 1 FROM audio_objects WHERE device_id = ? AND event_hash = ?",
        (device_id, event_hash),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such audio")
    storage = request.app.state.audio
    if isinstance(storage, LocalAudioStorage):
        path = storage.file_path(device_id, event_hash)
        return FileResponse(
            path, media_type="audio/flac", filename=f"{event_hash}.flac"
        )
    return RedirectResponse(storage.download_url(connection, device_id, event_hash))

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
            "SELECT timestamp, payload, hash FROM events WHERE device_id = ?"
            " AND kind = 'activity' ORDER BY id DESC",
            (device["id"],),
        ).fetchall()
        for row in rows:
            payload = json.loads(row["payload"])
            out.append(
                {
                    "device_id": device["id"],
                    "timestamp": row["timestamp"],
                    "label": payload.get("label", ""),
                    "seconds": payload.get("seconds", 0),
                    "audio_path": payload.get("audio_path", ""),
                    "hash": row["hash"],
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
    """Chain verification status, aggregated over the selected devices.

    Anchored: a pruned device verifies from its retention anchor.

    ``event_count`` mirrors the dashboard stat: dog-related events
    only (barks, activities) — recording start/stop bookkeeping is
    verified but not counted.
    """
    devices = _own_devices(connection, user["id"], device_ids)
    verified = True
    event_count = 0
    head_hash: str | None = None
    for device in devices:
        events = _device_events(connection, device["id"])
        event_count += chain.mirrored_event_count(events)
        if not retention.anchored_verify_chain(
            connection, device["id"], _raw_events(connection, device["id"])
        ):
            verified = False
        if events:
            head_hash = events[-1]["hash"]
    return {
        "verified": verified,
        "event_count": event_count,
        "head_hash": head_hash,
    }
