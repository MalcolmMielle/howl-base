"""Per-role limits for the hosted cloud: the single enforcement point.

There is no paid tier and no billing. Two roles exist, set only by the
operator directly in the database (``users.role`` — no API endpoint
writes it):

- ``user`` (default): the free tier everyone gets — a short cloud
  history, one device, no audio uploads, no evidence reports.
- ``owner``: the operator's own account — no limits.

Every router asks the same question here (``get_limits``); nothing
branches on user identity. When a limit is hit the caller raises
``limit_exceeded``: a structured 403 whose body carries the stable
``limit_exceeded`` error code, the limit's name, and a human-friendly
message pointing at the waitlist — the mailing waiting list the
dashboard's ``/#/waitlist`` page feeds (``BARK_CLOUD_WAITLIST_URL``
switches the pointer to an external signup page instead). The door
stays open for a future paid tier without building one.

Retention is expressed here too (``history_days``): ``None`` means
unlimited, a number means events older than that many days are pruned
from the cloud mirror at ingest (see retention.py). The device-side
store is never affected — the cloud is a mirror, not the source of
truth.
"""

from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException

ROLE_USER = "user"
ROLE_OWNER = "owner"

LIMIT_DEVICES = "devices"
LIMIT_AUDIO = "audio"
LIMIT_REPORTS = "reports"


@dataclass(frozen=True)
class Limits:
    """What one account may do. ``None`` means unlimited."""

    role: str
    history_days: int | None
    max_devices: int | None
    audio_allowed: bool
    reports_allowed: bool


def get_limits(user: dict[str, Any]) -> Limits:
    """Limits for one user row. Everyone flows through here — the
    owner included; never branch on user identity elsewhere.

    Unknown roles fail closed (treated as the free tier): the column
    is written only by the operator, but a typo must not grant
    unlimited access.
    """
    if user.get("role") == ROLE_OWNER:
        return Limits(
            role=ROLE_OWNER,
            history_days=None,
            max_devices=None,
            audio_allowed=True,
            reports_allowed=True,
        )
    from bark_monitor_cloud.config import get_settings

    days = get_settings().free_tier_retention_days
    return Limits(
        role=ROLE_USER,
        # 0 = the kill switch: keep everything (self-hosters).
        history_days=days if days > 0 else None,
        max_devices=1,
        audio_allowed=False,
        reports_allowed=False,
    )


def waitlist_link() -> str:
    """Where "join the waitlist" points.

    The operator's configured page when one exists
    (``BARK_CLOUD_WAITLIST_URL`` — e.g. a hosted mailing-list signup);
    otherwise this cloud's own waitlist page (``/#/waitlist``, a plain
    email form — see waitlist_router.py). With no ``base_url`` the
    link is relative, for callers that render it as a button anyway.
    """
    from bark_monitor_cloud.config import get_settings

    settings = get_settings()
    if settings.waitlist_url:
        return settings.waitlist_url
    base = settings.base_url.rstrip("/")
    return f"{base}/#/waitlist" if base else "/#/waitlist"


_LIMIT_MESSAGES: dict[str, str] = {
    LIMIT_DEVICES: "The free tier covers one device. Want more?",
    LIMIT_AUDIO: "The free tier does not store audio recordings. Want that?",
    LIMIT_REPORTS: "The free tier does not include evidence reports. Want them?",
}


def limit_message(limit: str) -> str:
    """The human-friendly text for hitting a limit: what the free tier
    keeps, plus the waitlist door — an address to leave an email at,
    never a chore like opening a repository issue."""
    what = _LIMIT_MESSAGES.get(
        limit,
        "This is not part of the free tier. Want more?",
    )
    link = waitlist_link()
    if link.startswith("http"):
        return f"{what} Join the waitlist: {link}"
    # The cloud's own waitlist page: relative (no base_url) — name the
    # place instead of printing a path that only works in a browser.
    return f"{what} Join the waitlist from the dashboard."


def limit_exceeded(limit: str) -> HTTPException:
    """The structured 4xx every enforcement point raises: a stable
    ``limit_exceeded`` error code, which limit was hit, and the
    waitlist message the dashboard and CLI can show as-is."""
    return HTTPException(
        status_code=403,
        detail={
            "error": "limit_exceeded",
            "limit": limit,
            "message": limit_message(limit),
        },
    )
