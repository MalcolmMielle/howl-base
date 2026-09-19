"""Matrix bot endpoints for the dashboard: link status and unlink.

The registration itself happens in the DM (``!register <pairing
code>`` handled by ``matrix_bot.py``); this router only tells the
dashboard what it needs to draw the Matrix tab:

- ``GET /api/matrix`` — is the bot enabled on this server, which
  account to DM, and is the signed-in user linked.
- ``POST /api/matrix/unlink`` — drop the link (switch Matrix account,
  or stop notifications/control through the DM).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from bark_monitor_cloud.deps import get_current_user, get_db

router = APIRouter(prefix="/api/matrix", tags=["matrix"])


class MatrixStatus(BaseModel):
    configured: bool
    """False when the server runs without the bot (nothing to DM)."""

    bot_user_id: str
    bot_homeserver: str
    linked: bool
    matrix_id: str | None
    last_notified_at: str | None
    """Last bark summary the bot delivered to the linked chat."""


@router.get("", response_model=MatrixStatus)
def matrix_status(
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> MatrixStatus:
    from bark_monitor_cloud.config import get_settings

    settings = get_settings()
    return MatrixStatus(
        configured=bool(settings.matrix_user_id),
        bot_user_id=settings.matrix_user_id,
        bot_homeserver=settings.matrix_homeserver,
        linked=user["matrix_id"] is not None,
        matrix_id=user["matrix_id"],
        last_notified_at=user["matrix_notify_at"],
    )


@router.post("/unlink", response_model=MatrixStatus)
def unlink_matrix(
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> MatrixStatus:
    """Drop the DM binding; a new ``!register`` can re-link later."""
    connection.execute(
        "UPDATE users SET matrix_id = NULL, matrix_room_id = NULL,"
        " matrix_cursor = 0, matrix_notify_at = NULL WHERE id = ?",
        (user["id"],),
    )
    connection.commit()
    fresh = connection.execute(
        "SELECT * FROM users WHERE id = ?", (user["id"],)
    ).fetchone()
    return matrix_status(dict(fresh), connection)
