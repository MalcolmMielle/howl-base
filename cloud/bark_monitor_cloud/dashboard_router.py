"""Read API for the dashboard: day aggregates, activity feed, chain status.

Day totals are *derived from the verified events*, not mirrored: bark
payloads carry the device-local day key, and both sides derive totals
with the same shared code (``bark_events.day_totals_from_events``).
Dashboard numbers are therefore recomputable from the chain — the
property the evidence PDF in Phase 2d will rely on.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from bark_monitor_cloud import chain
from bark_monitor_cloud.deps import get_current_user, get_db

router = APIRouter(prefix="/api", tags=["dashboard"])


def _own_device(connection: Any, user_id: int, device_id: int) -> dict[str, Any]:
    row = connection.execute(
        "SELECT * FROM devices WHERE id = ? AND user_id = ?",
        (device_id, user_id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such device")
    return dict(row)


def _bark_days(connection: Any, device_id: int) -> dict[str, int]:
    """Day totals derived from the device's verified event chain."""
    rows = connection.execute(
        "SELECT timestamp, kind, payload FROM events WHERE device_id = ?"
        " AND kind = 'bark' ORDER BY id ASC",
        (device_id,),
    ).fetchall()
    events = [dict(row) for row in rows]
    return chain.day_totals_from_events(events)


@router.get("/days")
def days(
    device_id: int,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> dict[str, int]:
    _own_device(connection, user["id"], device_id)
    return _bark_days(connection, device_id)


@router.get("/activities")
def activities(
    device_id: int,
    limit: int = 50,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> list[dict[str, Any]]:
    _own_device(connection, user["id"], device_id)
    rows = connection.execute(
        "SELECT timestamp, payload FROM events WHERE device_id = ?"
        " AND kind = 'activity' ORDER BY id DESC LIMIT ?",
        (device_id, limit),
    ).fetchall()
    out = []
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
    return out


@router.get("/integrity")
def integrity(
    device_id: int,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> dict[str, Any]:
    """Chain verification status for the mirrored history."""
    _own_device(connection, user["id"], device_id)
    rows = connection.execute(
        "SELECT timestamp, kind, payload, prev_hash, hash FROM events"
        " WHERE device_id = ? ORDER BY id ASC",
        (device_id,),
    ).fetchall()
    events = [dict(row) for row in rows]
    verified = chain.verify_chain(events)
    return {
        "verified": verified,
        "event_count": len(events),
        "head_hash": events[-1]["hash"] if events else None,
    }
