"""FastAPI dependencies: database handle and current user/device."""

from collections.abc import Iterator
from typing import Any

from fastapi import HTTPException, Request

from bark_monitor_cloud import security
from bark_monitor_cloud.db import ThreadLocalDb


def get_db(request: Request) -> Iterator[ThreadLocalDb]:
    """Yield the database facade, rolling back after the request.

    Connections are per-thread and live in the threadpool as long as
    the process does. A request that dies between ``execute()`` and
    ``commit()`` would otherwise leave its write transaction open on
    that thread's connection — holding the SQLite write lock until
    the thread happens to serve another request, and every other
    writer then fails with `database is locked` after the busy
    timeout (observed as 500s on /devices/pair while a device
    long-polled). The rollback is a no-op when nothing is pending.
    """
    db = request.app.state.db
    try:
        yield db
    finally:
        db.rollback()


def get_current_user(request: Request) -> dict[str, Any]:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing session token")
    claims = security.verify_session_token(header.removeprefix("Bearer "))
    if claims is None:
        raise HTTPException(status_code=401, detail="invalid session token")
    row = request.app.state.db.execute(
        "SELECT * FROM users WHERE id = ?", (int(claims["sub"]),)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=401, detail="unknown user")
    return dict(row)


def get_current_device(request: Request) -> dict[str, Any]:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing device token")
    token = header.removeprefix("Bearer ")
    row = request.app.state.db.execute(
        "SELECT * FROM devices WHERE device_token = ?", (token,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=401, detail="invalid device token")
    return dict(row)
