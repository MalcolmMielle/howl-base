"""Device lifecycle: create/pair/list/delete + audio consent (GDPR).

Pairing flow:
1. Signed-in user creates a device -> gets a one-time pairing code
   (valid `pairing_code_ttl_minutes`, one use).
2. The bark_monitor CLI runs `--cloud-pair CODE DEVICE_UID` and
   receives the long-lived device token (bound to DEVICE_UID so a
   leaked code cannot pair a different device).
3. The device then pushes events with the token.

Device count is tier-gated: free = 1 device, pro = 10 (402 when the
limit is hit). Audio consent withdrawal deletes all stored audio for
the device (GDPR Art. 7 promise from 2b).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from bark_monitor_cloud import security, tiers
from bark_monitor_cloud.db import iso, utcnow
from bark_monitor_cloud.deps import get_current_user, get_db

router = APIRouter(prefix="/devices", tags=["devices"])


class DeviceCreate(BaseModel):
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


class PairRequest(BaseModel):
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
    return DeviceOut(
        id=device["id"],
        name=device["name"],
        pairing_code=device["pairing_code"],
        acked_event_id=device["acked_event_id"],
        audio_consent=bool(consent["audio_consent"]) if consent else False,
        location=device["location"] or ""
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
    limits = tiers.user_limits(connection, user)
    count = connection.execute(
        "SELECT COUNT(*) FROM devices WHERE user_id = ?", (user["id"],)
    ).fetchone()[0]
    if count >= limits.max_devices:
        raise HTTPException(
            status_code=402,
            detail=(
                f"Your {limits.tier} plan allows {limits.max_devices} device(s). "
                "Upgrade to pro to add more."
            ),
        )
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
