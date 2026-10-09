"""Matrix bot persistence: user links, recorder commands, notifications.

All state the cloud Matrix bot works with lives in the shared SQLite
database, so this module deliberately has no Matrix dependency: the
niobot wiring (``matrix_bot.py``) is a thin layer on top and every
piece here is testable against the plain DB.

The bot is one account serving every hosted user (the operator's
account, not one per user). Per-user state:

- ``users.matrix_id`` / ``matrix_room_id``: the DM binding, written by
  ``!register <pairing code>``. The pairing code is *read* to identify
  the user, never consumed — the device still needs it to pair (and
  ``POST /devices/pair`` nulls it then).
- ``users.matrix_cursor`` / ``matrix_notify_at``: bark-notification
  coalescing. The cursor is the last event id covered by a sent
  notification; ``matrix_notify_at`` limits the send rate.

Recorder control travels through the ``commands`` table: the bot
(or the dashboard's ``POST /devices/{id}/command``) writes a row, the
device long-polls ``GET /devices/commands`` (see ``devices_router``),
which fetches-and-acks atomically.
"""

import json
from typing import Any

from bark_events import EVENT_KIND_BARK, day_totals_from_events
from bark_monitor_cloud.db import from_iso, iso, utcnow


COMMANDS = ("start", "stop", "pause", "unpause")


class MatrixLinkError(Exception):
    """Registration failed (unknown pairing code, bad command)."""


def link_by_pairing_code(
    connection: Any, pairing_code: str, matrix_id: str, room_id: str
) -> dict[str, Any]:
    """Bind a Matrix account to the cloud user owning this pairing code.

    The code is only read — device pairing still consumes it later.
    """
    device = connection.execute(
        "SELECT * FROM devices WHERE pairing_code = ?", (pairing_code,)
    ).fetchone()
    if device is None:
        raise MatrixLinkError("unknown pairing code")
    user = connection.execute(
        "SELECT * FROM users WHERE id = ?", (device["user_id"],)
    ).fetchone()
    if user is None:
        raise MatrixLinkError("unknown pairing code")
    connection.execute(
        "UPDATE users SET matrix_id = ?, matrix_room_id = ? WHERE id = ?",
        (matrix_id, room_id, user["id"]),
    )
    connection.commit()
    return dict(user)


def user_by_matrix_id(connection: Any, matrix_id: str) -> dict[str, Any] | None:
    row = connection.execute(
        "SELECT * FROM users WHERE matrix_id = ?", (matrix_id,)
    ).fetchone()
    return dict(row) if row is not None else None


def enqueue_command(
    connection: Any,
    user_id: int,
    command: str,
    device_name: str | None = None,
    now=None,
) -> list[str]:
    """Queue a recorder command for the user's devices.

    Returns the device names it was queued for (the bot reports them).
    """
    if command not in COMMANDS:
        raise MatrixLinkError(f"unknown command: {command}")
    created_at = iso(utcnow() if now is None else now)
    if device_name is None:
        rows = connection.execute(
            "SELECT id, name FROM devices WHERE user_id = ?", (user_id,)
        ).fetchall()
    else:
        rows = connection.execute(
            "SELECT id, name FROM devices WHERE user_id = ? AND name = ?",
            (user_id, device_name),
        ).fetchall()
    if not rows:
        raise MatrixLinkError("no such device")
    for row in rows:
        connection.execute(
            "INSERT INTO commands (device_id, command, created_at)"
            " VALUES (?, ?, ?)",
            (row["id"], command, created_at),
        )
    connection.commit()
    return [row["name"] for row in rows]


def enqueue_command_for_device(
    connection: Any, device_id: int, command: str, now=None
) -> None:
    """Queue a recorder command for one device row, by id.

    The dashboard knows the device id it controls; unlike
    ``enqueue_command`` this never fans out to same-named devices.
    """
    if command not in COMMANDS:
        raise MatrixLinkError(f"unknown command: {command}")
    connection.execute(
        "INSERT INTO commands (device_id, command, created_at)"
        " VALUES (?, ?, ?)",
        (device_id, command, iso(utcnow() if now is None else now)),
    )
    connection.commit()


def fetch_commands(
    connection: Any, device_id: int, ttl_seconds: int = 600, now=None
) -> list[str]:
    """Fetch-and-ack: return pending commands for the device.

    Every unfetched row is marked fetched — stale ones (older than
    the TTL) are dropped rather than delivered, so a `stop` queued
    while the Pi was offline does not fire hours later.
    """
    moment = utcnow() if now is None else now
    rows = connection.execute(
        "SELECT * FROM commands WHERE device_id = ? AND fetched_at IS NULL"
        " ORDER BY id",
        (device_id,),
    ).fetchall()
    commands: list[str] = []
    for row in rows:
        connection.execute(
            "UPDATE commands SET fetched_at = ? WHERE id = ?",
            (iso(moment), row["id"]),
        )
        age = (moment - from_iso(row["created_at"])).total_seconds()
        if age <= ttl_seconds:
            commands.append(row["command"])
    connection.commit()
    return commands


def pending_notifications(
    connection: Any, now, min_interval_seconds: int = 300
) -> list[dict[str, Any]]:
    """Users due a (coalesced) bark notification, and the message to send.

    One user barking produces many events per minute; the bot sends at
    most one summary per ``min_interval_seconds``, covering everything
    since that user's cursor.
    """
    users = connection.execute(
        "SELECT * FROM users WHERE matrix_id IS NOT NULL"
        " AND matrix_room_id IS NOT NULL"
    ).fetchall()
    out: list[dict[str, Any]] = []
    for user in users:
        if user["matrix_notify_at"] is not None:
            since = (now - from_iso(user["matrix_notify_at"])).total_seconds()
            if since < min_interval_seconds:
                continue
        rows = connection.execute(
            "SELECT e.id, e.timestamp, e.payload, d.name AS device_name"
            " FROM events e JOIN devices d ON e.device_id = d.id"
            " WHERE d.user_id = ? AND e.kind = ? AND e.id > ?"
            " ORDER BY e.id",
            (user["id"], EVENT_KIND_BARK, user["matrix_cursor"]),
        ).fetchall()
        if not rows:
            continue
        out.append(
            {
                "user_id": user["id"],
                "room_id": user["matrix_room_id"],
                "message": _notification_message(rows),
                "cursor": rows[-1]["id"],
            }
        )
    return out


def _notification_message(rows: list[Any]) -> str:
    """Coalesce bark event rows into one notification text."""
    per_device: dict[str, list[Any]] = {}
    for row in rows:
        per_device.setdefault(row["device_name"], []).append(row)
    parts = []
    for name, device_rows in per_device.items():
        seconds = sum(
            int(json.loads(row["payload"]).get("seconds", 0)) for row in device_rows
        )
        label = f"{name}: " if len(per_device) > 1 else ""
        parts.append(f"{label}{len(device_rows)} episode(s), {seconds}s of barking")
    return (
        "Bark monitor: " + "; ".join(parts) + f". Latest at {rows[-1]['timestamp']}."
    )


def mark_notified(connection: Any, user_id: int, cursor: int, now) -> None:
    """Record a successfully sent notification so it is never repeated."""
    connection.execute(
        "UPDATE users SET matrix_cursor = ?, matrix_notify_at = ? WHERE id = ?",
        (cursor, iso(now), user_id),
    )
    connection.commit()


def status_text(
    connection: Any, user_id: int, now, online_after_seconds: int = 90
) -> str:
    """Per-device status from cloud state (no device round-trip).

    Online = the device long-polled recently (``devices.last_seen``).
    Barking totals are derived from the verified event mirror, the
    same way dashboard numbers are.
    """
    devices = connection.execute(
        "SELECT * FROM devices WHERE user_id = ? ORDER BY id", (user_id,)
    ).fetchall()
    if not devices:
        return "No devices registered. Add one on the dashboard."
    lines = []
    for device in devices:
        online = False
        if device["last_seen"] is not None:
            age = (now - from_iso(device["last_seen"])).total_seconds()
            online = age <= online_after_seconds
        rows = connection.execute(
            "SELECT timestamp, kind, payload FROM events WHERE device_id = ?"
            " ORDER BY id",
            (device["id"],),
        ).fetchall()
        last_event = "never"
        barked = "0s"
        if rows:
            last_event = rows[-1]["timestamp"]
            bark_events = [
                {"kind": row["kind"], "payload": row["payload"]} for row in rows
            ]
            totals = day_totals_from_events(bark_events)
            if totals:
                latest_day = max(totals)
                barked = f"{totals[latest_day]}s on {latest_day}"
        lines.append(
            f"{device['name']}: {'online' if online else 'offline'},"
            f" last event {last_event}, barked {barked}"
        )
    return "\n".join(lines)
