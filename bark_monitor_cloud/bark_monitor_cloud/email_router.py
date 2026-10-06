"""Email notification endpoints for the dashboard: status and toggle.

The dashboard's Email channel card reads ``GET /api/email`` (is SMTP
configured, is the account opted in, where do digests go, at what local
time) and opts in/out through ``POST /api/email/notify`` — the browser
reports its IANA timezone so digests land at the user's own 08:30,
not the server's.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from bark_monitor_cloud.deps import get_current_user, get_db
from bark_monitor_cloud.mailer import smtp_configured

router = APIRouter(prefix="/api/email", tags=["email"])

# "08:00" .. "23:59", 24-hour clock.
_DIGEST_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _digest_time(minutes: int) -> str:
    """Minutes-of-day -> the "HH:MM" the dashboard shows."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


class EmailNotifyStatus(BaseModel):
    configured: bool
    """False when the server has no SMTP relay (nothing can be sent)."""

    enabled: bool
    email: str
    digest_time: str
    """When the daily digest arrives, "HH:MM" in the user's own zone."""

    digest_tz: str | None
    """IANA timezone reported by the browser; None = UTC."""

    last_notified_at: str | None
    """Last digest delivered to the account's inbox."""


def _status(user: dict[str, Any]) -> EmailNotifyStatus:
    return EmailNotifyStatus(
        configured=smtp_configured(),
        enabled=bool(user["email_notify_enabled"]),
        email=user["email"],
        digest_time=_digest_time(user["email_digest_minutes"]),
        digest_tz=user["email_digest_tz"],
        last_notified_at=user["email_notify_at"],
    )


@router.get("", response_model=EmailNotifyStatus)
def email_status(
    user: dict[str, Any] = Depends(get_current_user),
) -> EmailNotifyStatus:
    return _status(user)


class EmailNotifyToggle(BaseModel):
    # extra="forbid": fields like ``role`` are a 422, not a silent
    # ignore (role is operator-only, set directly in the database).
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    digest_time: str = ""
    tz: str = ""


@router.post("/notify", response_model=EmailNotifyStatus)
def set_email_notify(
    body: EmailNotifyToggle,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> EmailNotifyStatus:
    """Opt in or out of daily digests, and set the schedule.

    The cursor is kept across off/on: re-enabling must not replay every
    bark since the last digest. An absent ``digest_time`` or empty
    ``tz`` keeps the stored schedule — so opting out preserves it for
    the next opt-in.
    """
    minutes: int | None = None
    if body.digest_time != "":
        match = _DIGEST_TIME.fullmatch(body.digest_time)
        if match is None:
            raise HTTPException(
                status_code=422, detail="digest_time must be HH:MM (24h)"
            )
        minutes = int(match.group(1)) * 60 + int(match.group(2))
    connection.execute(
        "UPDATE users SET email_notify_enabled = ?,"
        " email_digest_minutes = COALESCE(?, email_digest_minutes),"
        " email_digest_tz = COALESCE(NULLIF(?, ''), email_digest_tz)"
        " WHERE id = ?",
        (1 if body.enabled else 0, minutes, body.tz, user["id"]),
    )
    connection.commit()
    fresh = connection.execute(
        "SELECT * FROM users WHERE id = ?", (user["id"],)
    ).fetchone()
    return _status(dict(fresh))
