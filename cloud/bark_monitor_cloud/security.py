"""Tokens: session JWTs, device tokens, pairing codes, magic links."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from bark_monitor_cloud.config import get_settings
from bark_monitor_cloud.db import iso, utcnow

# Ephemeral fallback when BARK_CLOUD_SECRET_KEY is unset (dev only).
# Generated ONCE per process: a per-call random secret would sign and
# verify with different keys, breaking every session immediately.
_EPHEMERAL_SECRET: str | None = None


def _secret() -> str:
    global _EPHEMERAL_SECRET
    configured = get_settings().secret_key
    if configured:
        return configured
    if _EPHEMERAL_SECRET is None:
        _EPHEMERAL_SECRET = secrets.token_hex(32)
    return _EPHEMERAL_SECRET


def create_session_token(user_id: int, email: str, ttl_minutes: int = 24 * 60) -> str:
    now = datetime.now(tz=timezone.utc)
    claims = {
        "sub": str(user_id),
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
    }
    return jwt.encode(claims, _secret(), algorithm="HS256")


def verify_session_token(token: str) -> dict[str, Any] | None:
    try:
        return jwt.decode(token, _secret(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def new_device_token() -> str:
    return "bdev_" + secrets.token_urlsafe(get_settings().device_token_bytes)


def new_pairing_code() -> str:
    # 8 characters from an unambiguous alphabet (no 0/O/1/I): easy to
    # read aloud or type into a CLI without confusion.
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    return "".join(secrets.choice(alphabet) for _ in range(8))


def new_magic_link_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Constant-ish hash for storing tokens at rest."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def magic_link_expiry() -> str:
    return iso(utcnow() + timedelta(minutes=get_settings().magic_link_ttl_minutes))


def pairing_code_expiry() -> str:
    return iso(utcnow() + timedelta(minutes=get_settings().pairing_code_ttl_minutes))
