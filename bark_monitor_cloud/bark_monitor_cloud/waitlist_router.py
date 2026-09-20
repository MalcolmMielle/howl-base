"""The waitlist: where people land when they want more than the free tier.

A mailing waiting list, deliberately dumb: a visitor leaves an email
(no account, no verification, no confirmation mail — the address is
simply stored), and the operator reads the list when there is
something to tell them (a paid tier taking shape, new limits). The
cloud never sends mail from here.

- ``POST /waitlist`` — public. One row per email (lowercased, deduped
  by the primary key); the response is friendly either way, so a
  re-subscription never looks like an error.
- ``GET /api/waitlist`` — owner-only (the same role that escapes
  every other limit). Lists what has been collected, oldest first.

Self-hosters who already run a mailing list can point
``BARK_CLOUD_WAITLIST_URL`` at its signup page instead: every waitlist
pointer (dashboard banner, limit messages) uses that link and this
router's endpoints become unused.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, EmailStr

from bark_monitor_cloud import limits
from bark_monitor_cloud.db import iso, utcnow
from bark_monitor_cloud.deps import get_current_user, get_db

router = APIRouter(prefix="/waitlist", tags=["waitlist"])

# The operator's view of the list: same module, different audience.
owner_router = APIRouter(prefix="/api/waitlist", tags=["waitlist"])


class WaitlistSubscribe(BaseModel):
    # extra="forbid": the endpoint takes an email, nothing else (and
    # certainly not a ``role`` — that is operator-only, in the DB).
    model_config = ConfigDict(extra="forbid")

    email: EmailStr


class WaitlistAck(BaseModel):
    status: str
    message: str


@router.post("", status_code=201, response_model=WaitlistAck)
def subscribe(
    body: WaitlistSubscribe,
    connection=Depends(get_db),
) -> WaitlistAck:
    """Join the waitlist. Public on purpose: someone hitting a free-tier
    limit may not have (or want) an account — asking them to open a
    repository issue is exactly the kind of wall this replaces."""
    email = body.email.lower()
    cursor = connection.execute(
        "INSERT OR IGNORE INTO waitlist (email, created_at) VALUES (?, ?)",
        (email, iso(utcnow())),
    )
    connection.commit()
    if cursor.rowcount == 0:
        return WaitlistAck(
            status="already_subscribed",
            message="You are already on the list — we'll email you when there is more.",
        )
    return WaitlistAck(
        status="subscribed",
        message="You're on the list — we'll email you when there is more.",
    )


class WaitlistEntry(BaseModel):
    email: str
    created_at: str


@owner_router.get("", response_model=list[WaitlistEntry])
def list_waitlist(
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> list[WaitlistEntry]:
    """Everything collected so far, oldest first. Owner-only: the list
    is the operator's, nobody else's."""
    if limits.get_limits(user).role != limits.ROLE_OWNER:
        raise HTTPException(status_code=403, detail="owner only")
    rows = connection.execute(
        "SELECT email, created_at FROM waitlist ORDER BY created_at ASC"
    ).fetchall()
    return [
        WaitlistEntry(email=row["email"], created_at=row["created_at"]) for row in rows
    ]
