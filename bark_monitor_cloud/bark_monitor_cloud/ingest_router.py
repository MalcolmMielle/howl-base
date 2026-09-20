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

Idempotent retries keep the pre-2c contract: a batch that reaches
back before the stored head is accepted with the overlap counted as
``duplicate`` (INSERT OR IGNORE), and only the suffix after the head
must verify. Free-tier retention adds the anchor case: when the
prefix was pruned (not stored), the same suffix logic applies
anchored at the retention anchor.

Free-tier retention is enforced as part of each push: events older
than the user's window are deleted (device store unaffected — only
the mirror is limited), with the chain anchor recorded so the
retained chain keeps verifying. The ack reports what was kept
(``accepted``/``duplicate``) and what the retention window dropped
(``pruned``), so the device-side log can say so.

Audio (FLAC) arrives through two routes:
- ``POST /ingest/audio-url`` — the device asks where to PUT one
  recording. R2 deployments get a presigned URL (direct upload, the
  app never proxies bytes); local storage gets this app's own
  ``PUT /ingest/audio/{event_hash}``.
- ``PUT /ingest/audio/{event_hash}`` — the local-storage upload
  target, device-token authenticated, consent-gated.

Audio upload is also a per-role limit (see limits.py): free-tier
accounts get a 403 ``limit_exceeded`` on both routes. The device
keeps its recordings locally either way — that is already the
default behaviour, so the refusal stays non-fatal.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from bark_monitor_cloud import chain, limits, retention
from bark_monitor_cloud.audio import LocalAudioStorage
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
    # Events the free-tier retention window dropped from the mirror
    # during this push (0 for unlimited-history accounts).
    pruned: int = 0


class AudioUploadRequest(BaseModel):
    """Device asks: where do I PUT this recording's FLAC?"""

    event_hash: str
    size_bytes: int = 0


class AudioUploadResponse(BaseModel):
    upload_url: str
    """Absolute presigned URL (R2) or this app's own upload path."""


def _effective_head(connection: Any, device_id: int) -> str:
    """The hash new events must chain from: the newest stored event,
    or the retention anchor when every stored event was pruned."""
    head_row = connection.execute(
        "SELECT hash FROM events WHERE device_id = ? ORDER BY id DESC LIMIT 1",
        (device_id,),
    ).fetchone()
    if head_row is not None:
        return head_row["hash"]
    return retention.anchor_hash(connection, device_id)


def _verify_pushed_segment(
    connection: Any, device_id: int, events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Verify the pushed segment; return the events to insert.

    Preserves the pre-2c at-least-once contract and adds the pruned-
    prefix case. The batch is a contiguous chain slice; the cloud's
    stored head (or the retention anchor when everything stored was
    pruned) splits it into an overlap the cloud already has (or no
    longer keeps) and a suffix that is genuinely new:

    - Fast path: the whole batch chains from the head -> insert all
      (INSERT OR IGNORE makes stored ones duplicates).
    - The batch reaches back before the head (retry, or prefix pruned
      under free-tier retention): find the event that chains from the
      head and verify the suffix from there. Overlap events that are
      still stored are re-inserted (-> duplicates); pruned ones are
      skipped (re-inserting would just be pruned again).
    - The overlap must still hash-verify internally: tampering in it
      is caught even though the cloud no longer has those rows.

    Raises 409 in every other case: the batch does not belong to this
    device's chain.
    """
    if not events:
        return []
    head = _effective_head(connection, device_id)

    # Fast path: the whole batch chains from the head (trivially true
    # for a fresh device, where head == anchor == genesis).
    if chain.verify_segment(events, head) is not None:
        return events

    # Find the suffix that extends the head: the event whose
    # prev_hash is the head. Everything before it is overlap the
    # cloud either already stores (retry) or pruned (retention).
    split = None
    for index, event in enumerate(events):
        if event["prev_hash"] == head:
            split = index
            break

    if split is None:
        # No event chains from the head. Last resort: the batch may
        # END at the head (pure re-delivery of everything already
        # stored) — its last event is the head itself.
        if events[-1]["hash"] == head and _internally_chains(events):
            # Pure re-delivery: everything in the batch is already
            # stored (or pruned); stored ones count as duplicates.
            stored = {
                row["hash"]
                for row in connection.execute(
                    "SELECT hash FROM events WHERE device_id = ?", (device_id,)
                ).fetchall()
            }
            return [e for e in events if e["hash"] in stored]
        raise HTTPException(
            status_code=409,
            detail="hash chain does not verify against stored head",
        )

    # The suffix must verify from the head.
    suffix = events[split:]
    if chain.verify_segment(suffix, head) is None:
        raise HTTPException(status_code=409, detail="hash chain does not verify")

    # The overlap before the split must hash-verify internally: a
    # tampered payload or a forged link inside the overlap is still
    # rejected, even when the cloud no longer retains those rows.
    overlap = events[:split]
    if overlap and not _internally_chains(overlap):
        raise HTTPException(status_code=409, detail="hash chain does not verify")

    # Overlap the cloud still stores -> duplicates after insert;
    # pruned overlap -> skip (it would be pruned again right after).
    stored = {
        row["hash"]
        for row in connection.execute(
            "SELECT hash FROM events WHERE device_id = ?", (device_id,)
        ).fetchall()
    }
    kept_overlap = [e for e in overlap if e["hash"] in stored]
    return kept_overlap + suffix


def _internally_chains(events: list[dict[str, Any]]) -> bool:
    """A batch-internal check: every event hashes from its own fields
    and chains from its predecessor — no stored state involved.

    Used for overlap segments the cloud already has (duplicates) or
    pruned away: their content must still be self-consistent.
    """
    previous: str | None = None
    for event in events:
        if previous is not None and event["prev_hash"] != previous:
            return False
        if (
            chain.hash_event(
                event["timestamp"], event["kind"], event["payload"], event["prev_hash"]
            )
            != event["hash"]
        ):
            return False
        previous = event["hash"]
    return True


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

    to_insert = _verify_pushed_segment(connection, device["id"], events)

    # INSERT OR IGNORE: still-stored overlap comes back as duplicate
    # — the same counters the pre-2c contract defined.
    accepted = 0
    duplicate = 0
    for event in to_insert:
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

    # Free-tier retention is enforced at push time (the device store
    # is unaffected; only the mirror is limited). Done after the
    # insert loop: the batch was verified against the pre-prune head,
    # and pruning only removes the *old* end of the chain. The count
    # travels back in the ack so the device-side log can say what the
    # mirror dropped.
    pruned = 0
    user = connection.execute(
        "SELECT * FROM users WHERE id = ?", (device["user_id"],)
    ).fetchone()
    if user is not None:
        pruned = retention.prune_user(connection, dict(user))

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
        acked_event_id=body.last_device_event_id,
        accepted=accepted,
        duplicate=duplicate,
        pruned=pruned,
    )


def _require_audio_allowed(connection: Any, device: dict[str, Any]) -> None:
    """Audio storage is an owner-only feature (free tier keeps audio
    on the device, which is already the default)."""
    user = connection.execute(
        "SELECT * FROM users WHERE id = ?", (device["user_id"],)
    ).fetchone()
    if user is None or not limits.get_limits(dict(user)).audio_allowed:
        raise limits.limit_exceeded(limits.LIMIT_AUDIO)


def _require_audio_consent(connection: Any, device_id: int) -> None:
    """Audio is opt-in per device (GDPR): 403 until consented."""
    consent = connection.execute(
        "SELECT audio_consent FROM consents WHERE device_id = ?", (device_id,)
    ).fetchone()
    if consent is None or not consent["audio_consent"]:
        raise HTTPException(status_code=403, detail="audio consent not granted")


def _require_known_event(connection: Any, device_id: int, event_hash: str) -> None:
    """Audio must belong to a verified event of this device."""
    known = connection.execute(
        "SELECT 1 FROM events WHERE device_id = ? AND hash = ?",
        (device_id, event_hash),
    ).fetchone()
    if known is None:
        raise HTTPException(status_code=404, detail="unknown event hash")


@router.post("/audio-url", response_model=AudioUploadResponse)
def audio_upload_url(
    body: AudioUploadRequest,
    request: Request,
    device: dict[str, Any] = Depends(get_current_device),
    connection=Depends(get_db),
) -> AudioUploadResponse:
    """Where the device uploads one recording's FLAC.

    R2: an absolute presigned PUT URL (the upload goes device → R2,
    never through the app). Local: this app's own upload path, where
    ``PUT /ingest/audio/{event_hash}`` below receives the bytes.
    """
    _require_audio_allowed(connection, device)
    _require_audio_consent(connection, device["id"])
    _require_known_event(connection, device["id"], body.event_hash)
    storage = request.app.state.audio
    url = storage.presign_upload(connection, device["id"], body.event_hash)
    return AudioUploadResponse(upload_url=url)


@router.put("/audio/{event_hash}")
async def upload_audio(
    event_hash: str,
    request: Request,
    device: dict[str, Any] = Depends(get_current_device),
    connection=Depends(get_db),
) -> Response:
    """Local-backend upload target: the FLAC bytes for one event.

    Device-token authenticated (same as event push), consent-gated;
    the bytes land on disk and a row in ``audio_objects``.
    """
    _require_audio_allowed(connection, device)
    _require_audio_consent(connection, device["id"])
    _require_known_event(connection, device["id"], event_hash)

    storage = request.app.state.audio
    if not isinstance(storage, LocalAudioStorage):
        # R2 deployments upload via the presigned URL; this route is
        # only for the local backend.
        raise HTTPException(status_code=409, detail="audio uploads go via R2 URL")
    data = await request.body()
    storage.store(connection, device["id"], event_hash, data)
    return Response(status_code=204)
