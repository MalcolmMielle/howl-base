"""Evidence reports: turn one verified episode into a downloadable PDF.

A *report* packages a single bark-monitor episode (one hashed activity
event) into a printable, forwardable PDF. The numbers it shows are the
ones the dashboard already derives from the verified chain - the barking
seconds per day, the mirrored event count, the chain head - so anyone
with the stored events can recompute every line. That is the point: an
evidence PDF is a snapshot of the tamper-evident chain, not a claim the
app makes on its own.

Generation is metered against the free tier's PDF limit (``tiers.pdfs_per_month``).
A per-user, per-month counter in ``pdf_meters`` does the counting, so the
limit is real from day one and the number in the PDF always matches what
the dashboard badge shows.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from bark_monitor_cloud import chain, retention, tiers
from bark_monitor_cloud.db import utcnow
from bark_monitor_cloud.deps import get_current_user, get_db
from bark_monitor_cloud.pdf import EvidenceReport, build_evidence_pdf

router = APIRouter(prefix="/api/evidence", tags=["evidence"])


def _events(
    connection: Any,
    device_id: int,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Events for one device, oldest first (with the synthetic ``id``)."""
    query = (
        "SELECT id, timestamp, kind, payload, prev_hash, hash FROM events "
        "WHERE device_id = ?"
    )
    params: tuple[Any, ...] = (device_id,)
    if kind is not None:
        query += " AND kind = ?"
        params += (kind,)
    query += " ORDER BY id ASC"
    return [dict(row) for row in connection.execute(query, params).fetchall()]


def _day_of_episode(bark_events: list[dict[str, Any]], episode_id: int) -> str | None:
    """The device-local day of an episode: the day key of the last bark
    event before it. The device appends the bark then the activity for the
    same episode, so this is the day the episode happened, derived purely
    from the chain (no server-side timezone guess)."""
    day: str | None = None
    for event in bark_events:
        if event["id"] >= episode_id:
            break
        candidate = json.loads(event["payload"]).get("day")
        if candidate is not None:
            day = candidate
    return day


def _week_total(day_totals: dict[str, int], day: str | None) -> int:
    """Barking seconds over the 7 days ending ``day`` (all recorded days
    when ``day`` is unknown)."""
    if not day:
        return sum(day_totals.values())
    try:
        end = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        return sum(day_totals.values())
    window_start = end - timedelta(days=6)
    total = 0
    for key, seconds in day_totals.items():
        try:
            that_day = datetime.strptime(key, "%Y-%m-%d").date()
        except ValueError:
            continue
        if window_start <= that_day <= end:
            total += seconds
    return total


def _report_for(
    connection: Any,
    device: dict[str, Any],
    episode: dict[str, Any],
) -> EvidenceReport:
    """Assemble one ``EvidenceReport`` from the device + episode rows.

    Every number is pulled from the device's verified events, not stored
    by the report: the totals come from ``chain.day_totals_from_events``
    (the dashboard's read), the chain verdict from the anchor-aware
    verifier, and the head from the stored rows.
    """
    device_id = device["id"]
    payload = json.loads(episode["payload"])

    bark_events = _events(connection, device_id, kind="bark")
    day_totals = chain.day_totals_from_events(bark_events)
    all_events = _events(connection, device_id)
    day = _day_of_episode(bark_events, episode["id"])

    head_hash = all_events[-1]["hash"] if all_events else None
    chain_verified = retention.anchored_verify_chain(
        connection, device_id, all_events
    )

    audio_row = connection.execute(
        "SELECT 1 FROM audio_objects WHERE device_id = ? AND event_hash = ?",
        (device_id, episode["hash"]),
    ).fetchone()

    return EvidenceReport(
        device_name=device["name"],
        device_location=device.get("location") or "",
        label=payload.get("label") or f"{episode['kind']} episode",
        duration_seconds=int(payload.get("seconds", 0)),
        occurred_at=datetime.fromisoformat(episode["timestamp"]),
        event_hash=episode["hash"],
        prev_hash=episode["prev_hash"],
        head_hash=head_hash,
        chain_verified=chain_verified,
        anchor_hash=retention.anchor_hash(connection, device_id),
        total_events=len(all_events),
        day_seconds=day_totals.get(day, 0),
        week_seconds=_week_total(day_totals, day),
        audio_url=f"/api/audio/{device_id}/{episode['hash']}",
        audio_available=audio_row is not None,
        report_created_at=utcnow(),
    )


@router.get("/{device_id}/{event_hash}")
def evidence_report(
    device_id: int,
    event_hash: str,
    connection=Depends(get_db),
    user=Depends(get_current_user),
) -> Response:
    """One evidence PDF for a verified episode, metered per month.

    Ownership is checked on the device; the episode must belong to it. A
    free user is stopped at ``pdfs_per_month`` (a 403 naming the limit and
    the upgrade); pro users are only bounded by their larger allowance.
    """
    device = connection.execute(
        "SELECT * FROM devices WHERE id = ? AND user_id = ?",
        (device_id, user["id"]),
    ).fetchone()
    if device is None:
        raise HTTPException(status_code=404, detail="no such device")

    episode = connection.execute(
        "SELECT * FROM events WHERE device_id = ? AND hash = ?",
        (device_id, event_hash),
    ).fetchone()
    if episode is None:
        raise HTTPException(status_code=404, detail="no such episode")

    limits = tiers.user_limits(connection, user)
    used = tiers.pdfs_used_this_month(connection, user["id"])
    if used >= limits.pdfs_per_month:
        raise HTTPException(
            status_code=403,
            detail=(
                f"{limits.tier} plan includes {limits.pdfs_per_month} evidence "
                f"PDF(s) per month, and the limit is reached. Upgrade to pro for "
                f"{limits.pdfs_per_month * 40} more."
            ),
        )

    tiers.consume_pdf_meter(connection, user["id"])
    connection.commit()

    report = _report_for(connection, dict(device), dict(episode))
    pdf_bytes = build_evidence_pdf(report)
    filename = f'bark-evidence-{event_hash[:12]}.pdf'
    return Response(
        pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
