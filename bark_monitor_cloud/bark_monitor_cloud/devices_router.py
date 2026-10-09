"""Device lifecycle: create/pair/list/delete + audio consent (GDPR).

Pairing flow:
1. Signed-in user creates a device -> gets a one-time pairing code
   (valid `pairing_code_ttl_minutes`, one use).
2. The bark_monitor CLI runs `--cloud-pair CODE DEVICE_UID` and
   receives the long-lived device token (bound to DEVICE_UID so a
   leaked code cannot pair a different device).
3. The device then pushes events with the token.

One machine (DEVICE_UID) is at most one device row. Pairing a new
row from an already-paired machine *moves* the machine: the old row
is retired (token rotated, uid freed, fresh pairing code) — see
``pair_device``. The dashboard can also unpair a device itself
(``unpair_device``): the headless recorder notices the dead token on
its next poll and re-runs its pairing wizard, so a device can be
moved to a new account or server entirely from the cloud.

Device count is limit-gated through ``limits.get_limits`` (free tier
= 1 device; a 403 ``limit_exceeded`` naming the limit when hit).
Audio consent withdrawal deletes all stored audio for the device
(GDPR Art. 7 promise from 2b).
"""

import time
from typing import Any

from bark_events import DeviceState, device_state
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from bark_monitor_cloud import limits, matrix_store, security
from bark_monitor_cloud.config import get_settings
from bark_monitor_cloud.db import from_iso, iso, utcnow
from bark_monitor_cloud.deps import get_current_device, get_current_user, get_db

router = APIRouter(prefix="/devices", tags=["devices"])


class DeviceCreate(BaseModel):
    # No endpoint accepts fields it does not define: a client trying
    # to smuggle in e.g. ``role`` gets a 422 instead of a silent
    # ignore (role is operator-only, set directly in the database).
    model_config = ConfigDict(extra="forbid")

    name: str
    # Optional per-device preferences at creation:
    # - location is a free-form place label (e.g. Backyard).
    # - record_audio seeds the device audio consent (off by default).
    location: str = ""
    record_audio: bool = False


class DeviceOut(BaseModel):
    id: int
    name: str
    pairing_code: str | None
    acked_event_id: int
    audio_consent: bool
    location: str
    # The machine's current state, what the recording-control buttons
    # reflect: the bark_events.DeviceState the device reports, or the
    # cloud-derived OFFLINE/UNKNOWN when it cannot use one.
    state: DeviceState


class PairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pairing_code: str
    device_uid: str


class PairResponse(BaseModel):
    device_token: str
    device_name: str


def _device_out(connection: Any, device_id: int) -> DeviceOut:
    device = connection.execute(
        "SELECT * FROM devices WHERE id = ?", (device_id,)
    ).fetchone()
    consent = connection.execute(
        "SELECT audio_consent FROM consents WHERE device_id = ?", (device_id,)
    ).fetchone()
    # Same freshness window the Matrix bot's !status uses
    # (``matrix_store.status_text``): within 90s = the poller is
    # holding its long-poll open, so commands reach it.
    online = False
    if device["last_seen"] is not None:
        age = (utcnow() - from_iso(device["last_seen"])).total_seconds()
        online = age <= 90
    if not online:
        state = DeviceState.OFFLINE
    else:
        # Missing/unparseable stored values read back as UNKNOWN.
        state = device_state(device["recording_state"])
    return DeviceOut(
        id=device["id"],
        name=device["name"],
        pairing_code=device["pairing_code"],
        acked_event_id=device["acked_event_id"],
        audio_consent=bool(consent["audio_consent"]) if consent else False,
        location=device["location"] or "",
        state=state,
    )


@router.get("", response_model=list[DeviceOut])
def list_devices(
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> list[DeviceOut]:
    rows = connection.execute(
        "SELECT id FROM devices WHERE user_id = ? ORDER BY id", (user["id"],)
    ).fetchall()
    return [_device_out(connection, row["id"]) for row in rows]


@router.post("", status_code=201, response_model=DeviceOut)
def create_device(
    body: DeviceCreate,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> DeviceOut:
    user_limits = limits.get_limits(user)
    count = connection.execute(
        "SELECT COUNT(*) FROM devices WHERE user_id = ?", (user["id"],)
    ).fetchone()[0]
    if user_limits.max_devices is not None and count >= user_limits.max_devices:
        raise limits.limit_exceeded(limits.LIMIT_DEVICES)
    device = connection.execute(
        "INSERT INTO devices (user_id, name, device_token, pairing_code,"
        " created_at, location) VALUES (?, ?, ?, ?, ?, ?)",
        (
            user["id"],
            body.name,
            security.new_device_token(),
            security.new_pairing_code(),
            iso(utcnow()),
            body.location,
        ),
    )
    device_id = device.lastrowid
    connection.execute(
        "INSERT INTO consents (device_id, audio_consent) VALUES (?, ?)",
        (device_id, 1 if body.record_audio else 0),
    )
    connection.commit()
    return _device_out(connection, int(device_id))


@router.post("/pair", response_model=PairResponse)
def pair_device(body: PairRequest, connection=Depends(get_db)) -> PairResponse:
    """Claim a pairing code from the device side (no user session)."""
    row = connection.execute(
        "SELECT * FROM devices WHERE pairing_code = ?", (body.pairing_code,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="unknown pairing code")

    # One physical device may only ever be one cloud device (the
    # device_uid UNIQUE constraint enforces it). Pairing a *new*
    # device row from an already-paired machine is the user moving
    # their recorder to the new row: retire the old row — its token
    # stops working (the old recorder loses access), the uid is
    # freed, and a fresh pairing code makes it honestly show as
    # "waiting to pair": an empty slot to claim with another machine
    # or delete on the dashboard. Nothing is silently deleted.
    # A *different account's* row gets a plain 409 with no details:
    # the pairing endpoint is unauthenticated, the code is the only
    # credential, and device names must not leak cross-account.
    clash = connection.execute(
        "SELECT * FROM devices WHERE device_uid = ? AND id != ?",
        (body.device_uid, row["id"]),
    ).fetchone()
    if clash is not None:
        if clash["user_id"] != row["user_id"]:
            raise HTTPException(
                status_code=409,
                detail="This device is already paired to another account.",
            )
        connection.execute(
            "UPDATE devices SET device_token = ?, device_uid = NULL,"
            " pairing_code = ? WHERE id = ?",
            (security.new_device_token(), security.new_pairing_code(), clash["id"]),
        )

    # Rotate the token on pairing so a reused/leaked old token stops
    # working, and bind the code to this device uid.
    token = security.new_device_token()
    connection.execute(
        "UPDATE devices SET device_token = ?, device_uid = ?, pairing_code = NULL"
        " WHERE id = ?",
        (token, body.device_uid, row["id"]),
    )
    connection.commit()
    return PairResponse(device_token=token, device_name=row["name"])


class CommandsOut(BaseModel):
    commands: list[str]


@router.get("/commands", response_model=CommandsOut)
def device_commands(
    # 30s is the protocol cap the device side also documents: the
    # maximum a long-poll may be held open (threadpool occupation).
    wait: int = Query(default=0, ge=0, le=30),
    # What the device's recorder is doing right now, a
    # ``bark_events.DeviceState`` value, sent on every poll so the
    # dashboard can reflect the machine's current state. A value this
    # server cannot parse (a newer device's state, garbage) degrades to
    # UNKNOWN rather than failing the poll — command delivery must
    # keep working whatever a device reports. Optional: recorders
    # predating state reporting leave the stored value alone.
    state: str | None = Query(default=None),
    device: dict[str, Any] = Depends(get_current_device),
    connection=Depends(get_db),
) -> CommandsOut:
    """Long-poll for recorder commands (device-token authenticated).

    With ``wait > 0`` the request is held open until a command arrives
    or the wait elapses, so a `!stop` in the DM applies within a
    round-trip instead of a poll interval. The bot writes commands in
    its own process, so the wait loop re-checks the table — SQLite
    reads are cheap and the 0.25s step bounds delivery latency.

    Liveness (``devices.last_seen``) and the reported recorder state
    (``devices.recording_state``) are written once on arrival, not
    in the wait loop: an idle long-poll then holds no write lock
    while it waits (the loop only reads), and the previous
    UPDATE-per-re-check multiplied write contention ~100x per poll.
    ``fetch_commands`` is fetch-and-ack: every unfetched row is
    marked fetched there, stale ones (past the TTL) are dropped (see
    ``matrix_store.fetch_commands``). The bot's ``!status`` reports
    liveness from ``last_seen``.
    """

    ttl = get_settings().command_ttl_seconds
    if state is None:
        connection.execute(
            "UPDATE devices SET last_seen = ? WHERE id = ?",
            (iso(utcnow()), device["id"]),
        )
    else:
        connection.execute(
            "UPDATE devices SET last_seen = ?, recording_state = ? WHERE id = ?",
            (iso(utcnow()), device_state(state).value, device["id"]),
        )
    connection.commit()
    deadline = time.monotonic() + wait
    while True:
        commands = matrix_store.fetch_commands(connection, device["id"], ttl, utcnow())
        if commands or time.monotonic() >= deadline:
            return CommandsOut(commands=commands)
        time.sleep(0.25)


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str


@router.post("/{device_id}/command")
def send_command(
    device_id: int,
    body: CommandRequest,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> dict[str, str]:
    """Queue a recorder command from the dashboard.

    The dashboard is a second producer of the same ``commands`` table
    the Matrix bot writes: the device picks the row up on its next
    ``GET /devices/commands`` long-poll and applies it to the recorder
    (start/stop/pause/unpause — see ``CommandPoller.apply``). Queued
    commands expire with the table's TTL, so one sent to an offline
    device is dropped rather than firing when it comes back.
    """
    if body.command not in matrix_store.COMMANDS:
        raise HTTPException(status_code=422, detail="unknown command")
    row = connection.execute(
        "SELECT id FROM devices WHERE id = ? AND user_id = ?",
        (device_id, user["id"]),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such device")
    matrix_store.enqueue_command_for_device(connection, device_id, body.command)
    return {"queued": body.command}


@router.post("/{device_id}/pairing-code", response_model=DeviceOut)
def new_pairing_code(
    device_id: int,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> DeviceOut:
    """Regenerate the pairing code of an existing device.

    Two uses: re-pairing a device that lost its token (the code was
    nulled when it paired), and linking the Matrix bot — `!register`
    identifies the account through an unconsumed pairing code, so an
    already-paired user regenerates one to register with.
    """
    row = connection.execute(
        "SELECT id FROM devices WHERE id = ? AND user_id = ?",
        (device_id, user["id"]),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such device")
    connection.execute(
        "UPDATE devices SET pairing_code = ? WHERE id = ?",
        (security.new_pairing_code(), device_id),
    )
    connection.commit()
    return _device_out(connection, device_id)


@router.post("/{device_id}/unpair", response_model=DeviceOut)
def unpair_device(
    device_id: int,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> DeviceOut:
    """Cloud-initiated re-pair: reset the pairing from the dashboard.

    The recorder may run headless (snap daemon, docker), so moving it
    to a new server or account is driven from the cloud, not the
    device: rotate the device token — the running recorder's next
    poll gets a 401 and it re-runs its pairing wizard — free the
    device uid, and issue a fresh pairing code, leaving the row an
    honest "waiting to pair" slot exactly like ``pair_device`` leaves
    a retired row.
    """
    row = connection.execute(
        "SELECT id FROM devices WHERE id = ? AND user_id = ?",
        (device_id, user["id"]),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such device")
    connection.execute(
        "UPDATE devices SET device_token = ?, device_uid = NULL,"
        " pairing_code = ? WHERE id = ?",
        (security.new_device_token(), security.new_pairing_code(), device_id),
    )
    connection.commit()
    return _device_out(connection, device_id)


@router.delete("/{device_id}", status_code=204)
def delete_device(
    device_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> Response:
    """GDPR erasure: deleting a device removes its events and audio."""
    row = connection.execute(
        "SELECT * FROM devices WHERE id = ? AND user_id = ?",
        (device_id, user["id"]),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such device")
    # Delete stored audio first: the audio_objects rows cascade with
    # the device, but the blobs (disk or R2) need explicit removal.
    audio = request.app.state.audio
    audio.delete_device_audio(connection, device_id)
    connection.execute("DELETE FROM devices WHERE id = ?", (device_id,))
    connection.commit()
    return Response(status_code=204)


@router.post("/{device_id}/audio-consent")
def set_audio_consent(
    device_id: int,
    granted: bool,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> dict[str, bool]:
    """Explicit per-device audio consent (GDPR Art. 7: granular,
    logged, withdrawable). Withdrawal deletes all stored audio."""
    row = connection.execute(
        "SELECT id FROM devices WHERE id = ? AND user_id = ?",
        (device_id, user["id"]),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such device")
    connection.execute(
        "UPDATE consents SET audio_consent = ?, granted_at = ?,"
        " withdrawn_at = ? WHERE device_id = ?",
        (
            int(granted),
            iso(utcnow()) if granted else None,
            None if granted else iso(utcnow()),
            device_id,
        ),
    )
    if not granted:
        # Withdrawal = erasure of the audio it covered.
        request.app.state.audio.delete_device_audio(connection, device_id)
    connection.commit()
    return {"audio_consent": granted}
