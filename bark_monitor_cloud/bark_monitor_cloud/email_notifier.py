"""Bark digests by email: one summary per user, at their chosen local time.

A background loop (see ``main.py``) calls ``send_due_digests``
periodically. A user is due when, in their own timezone, the local
time of day has passed their chosen digest time (``users.email_digest_minutes``,
minutes of the day) and no digest has gone out yet today (local
date) — so 08:30 in Zurich and 08:30 in Vancouver are both 08:30,
whatever the server clock says. The per-user cursor
(``users.email_cursor``) marks the last event covered by a digest; the
summary covers everything since. No SMTP relay configured disables the
whole path cheaply.
"""

import sys
from email.message import EmailMessage
from typing import Any
from zoneinfo import ZoneInfo

from bark_events import EVENT_KIND_BARK

from bark_monitor_cloud import mailer
from bark_monitor_cloud.config import get_settings
from bark_monitor_cloud.db import from_iso, iso, utcnow
from bark_monitor_cloud.matrix_store import _notification_message


def _timezone(name: str | None) -> ZoneInfo:
    """The user's zone, UTC for unknown/unset names."""
    try:
        return ZoneInfo(name or "UTC")
    except Exception:  # noqa: BLE001 - a bad tz name must not kill the loop
        return ZoneInfo("UTC")


def _due_rows(connection: Any, user: dict[str, Any], moment) -> list[Any] | None:
    """Bark events to summarize, or None when the user is not due.

    Due = enabled, the local time of day has passed the user's chosen
    digest time, and no digest has been sent yet on this local date.
    DST is handled by the date comparison: a shorter/longer day only
    shifts the moment the time-of-day check passes, never duplicates.
    """
    if not user["email_notify_enabled"]:
        return None
    tz = _timezone(user["email_digest_tz"])
    local = moment.astimezone(tz)
    if local.hour * 60 + local.minute < user["email_digest_minutes"]:
        return None
    if user["email_notify_at"] is not None:
        last_local = from_iso(user["email_notify_at"]).astimezone(tz)
        if last_local.date() == local.date():
            return None
    rows = connection.execute(
        "SELECT e.id, e.timestamp, e.payload, d.name AS device_name"
        " FROM events e JOIN devices d ON e.device_id = d.id"
        " WHERE d.user_id = ? AND e.kind = ? AND e.id > ?"
        " ORDER BY e.id",
        (user["id"], EVENT_KIND_BARK, user["email_cursor"]),
    ).fetchall()
    return rows or None


def send_due_digests(connection: Any, now=None) -> int:
    """Send every due digest; returns how many emails went out.

    Never raises: one user's failing relay must not block the others —
    their cursor stays behind and the next pass retries.
    """
    if not get_settings().smtp_url:
        return 0
    moment = utcnow() if now is None else now
    users = connection.execute(
        "SELECT * FROM users WHERE email_notify_enabled = 1"
    ).fetchall()
    sent = 0
    for row in users:
        user = dict(row)
        rows = _due_rows(connection, user, moment)
        if rows is None:
            continue
        settings = get_settings()
        message = EmailMessage()
        message["To"] = user["email"]
        message["From"] = settings.smtp_from
        message["Subject"] = "Bark monitor: daily barking summary"
        message.set_content(
            _notification_message(rows)
            + "\n\n--\nYou receive this because email notifications are"
            " enabled for your bark monitor account."
        )
        try:
            mailer.deliver_message(message)
        except Exception as error:  # noqa: BLE001 - the loop must survive
            print(
                f"[email-notify] digest to {user['email']} failed: {error}",
                file=sys.stderr,
            )
            continue
        connection.execute(
            "UPDATE users SET email_cursor = ?, email_notify_at = ? WHERE id = ?",
            (rows[-1]["id"], iso(moment), user["id"]),
        )
        connection.commit()
        sent += 1
    return sent
