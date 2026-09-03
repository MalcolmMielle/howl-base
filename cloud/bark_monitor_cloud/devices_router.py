"""Device lifecycle: create/pair/list/delete + audio consent (GDPR).

Pairing flow:
1. Signed-in user creates a device -> gets a one-time pairing code
   (valid `pairing_code_ttl_minutes`, one use).
2. The bark_monitor CLI runs `--cloud-pair CODE DEVICE_UID` and
   receives the long-lived device token (bound to DEVICE_UID so a
   leaked code cannot pair a different device).
3. The device then pushes events with the token.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from bark_monitor_cloud import security
from bark_monitor_cloud.db import iso, utcnow
from bark_monitor_cloud.deps import get_current_user, get_db

router = APIRouter(prefix="/devices", tags=["devices"])


class DeviceCreate(BaseModel):
    name: str


class DeviceOut(BaseModel):
    id: int
    name: str
    pairing_code: str | None
    acked_event_id: int
    audio_consent: bool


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
    # Free tier: one device. The tier check comes from billing (2c);
    # until then everyone can create devices.
    device = connection.execute(
        "INSERT INTO devices (user_id, name, device_token, pairing_code,"
        " created_at) VALUES (?, ?, ?, ?, ?)",
        (
            user["id"],
            body.name,
            security.new_device_token(),
            security.new_pairing_code(),
            iso(utcnow()),
        ),
    )
    device_id = device.lastrowid
    connection.execute(
        "INSERT INTO consents (device_id, audio_consent) VALUES (?, 0)",
        (device_id,),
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
    connection.execute("DELETE FROM devices WHERE id = ?", (device_id,))
    connection.commit()
    return Response(status_code=204)


@router.post("/{device_id}/audio-consent")
def set_audio_consent(
    device_id: int,
    granted: bool,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> dict[str, bool]:
    """Explicit per-device audio consent (GDPR Art. 7: granular,
    logged, withdrawable). Withdrawal deletes all stored audio (2c)."""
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
    connection.commit()
    return {"audio_consent": granted}
