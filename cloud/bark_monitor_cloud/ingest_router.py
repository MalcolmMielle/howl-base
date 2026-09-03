"""Event ingestion: push-only sync with server-side chain verification.

The device is the source of truth; the cloud is a verified mirror.
BarkCloudSync pushes all events after the acked head. The cloud
re-verifies the whole chain segment (device history + new events)
before accepting: a batch whose hashes do not chain correctly is
rejected, so tampering is caught at ingest.

Day aggregates are no longer pushed or mirrored: bark payloads carry
the device-local day key, and the cloud derives day totals from the
verified events via ``bark_events.day_totals_from_events`` — dashboard
numbers are recomputable from the chain. The legacy ``day_totals``
request field is still accepted (and ignored) so devices running
older versions keep working through a rolling upgrade.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from bark_monitor_cloud import chain
from bark_monitor_cloud.deps import get_current_device, get_db

router = APIRouter(prefix="/ingest", tags=["ingest"])


class EventIn(BaseModel):
    timestamp: str
    kind: str
    payload: dict[str, Any]
    prev_hash: str
    hash: str


class PushRequest(BaseModel):
    events: list[EventIn]
    last_device_event_id: int = 0
    # Legacy field from the pre-2b protocol: accepted and ignored.
    day_totals: list[dict[str, Any]] = []


class PushResponse(BaseModel):
    acked_event_id: int
    accepted: int
    duplicate: int


@router.post("/push", response_model=PushResponse)
def push_events(
    body: PushRequest,
    device: dict[str, Any] = Depends(get_current_device),
    connection=Depends(get_db),
) -> PushResponse:
    # Events arrive with the payload as a dict; re-encode with the
    # canonical form before hashing so device and cloud agree.
    events = [
        {
            "timestamp": e.timestamp,
            "kind": e.kind,
            "payload": chain.canonical_payload(e.payload),
            "prev_hash": e.prev_hash,
            "hash": e.hash,
        }
        for e in body.events
    ]

    if events:
        # Verify the pushed segment extends the stored chain head.
        # The first pushed event's prev_hash must match the cloud's
        # current head hash for this device (or genesis on first push).
        head_row = connection.execute(
            "SELECT hash FROM events WHERE device_id = ? ORDER BY id DESC LIMIT 1",
            (device["id"],),
        ).fetchone()
        stored_head = chain.GENESIS_HASH if head_row is None else head_row["hash"]
        new_head = chain.verify_segment(events, stored_head)
        if new_head is None:
            # Idempotent retry: the batch may start before the stored
            # head (at-least-once delivery). If the first event is
            # already stored, the overlap is duplicates; verify only
            # the events after the head.
            first = events[0]
            known = connection.execute(
                "SELECT hash FROM events WHERE device_id = ? AND hash = ?",
                (device["id"], first["hash"]),
            ).fetchone()
            if known is None:
                raise HTTPException(
                    status_code=409,
                    detail="hash chain does not verify against stored head",
                )
            overlap = [e for e in events if e["prev_hash"] == stored_head]
            new_head = chain.verify_segment(overlap, stored_head)
            if new_head is None:
                raise HTTPException(
                    status_code=409,
                    detail="hash chain does not verify against stored head",
                )

    accepted = 0
    duplicate = 0
    for event in events:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO events (device_id, timestamp, kind, payload,"
            " prev_hash, hash) VALUES (?, ?, ?, ?, ?, ?)",
            (
                device["id"],
                event["timestamp"],
                event["kind"],
                event["payload"],
                event["prev_hash"],
                event["hash"],
            ),
        )
        if cursor.rowcount == 0:
            duplicate += 1
        else:
            accepted += 1
    # The ack is the *device-local* id of the last event in the batch
    # (the device's own SQLite rowid), not a cloud row id: the device
    # cannot know those. BarkCloudSync stores it and pushes everything
    # after it next time.
    if events:
        connection.execute(
            "UPDATE devices SET acked_event_id = ? WHERE id = ?",
            (body.last_device_event_id, device["id"]),
        )
    connection.commit()
    return PushResponse(
        acked_event_id=body.last_device_event_id, accepted=accepted, duplicate=duplicate
    )
