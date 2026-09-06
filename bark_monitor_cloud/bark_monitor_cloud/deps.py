"""FastAPI dependencies: database handle and current user/device."""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import HTTPException, Request

from bark_monitor_cloud import security


def get_db(request: Request) -> sqlite3.Connection:
    return request.app.state.db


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
