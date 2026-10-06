"""Magic-link email authentication: passwordless, GDPR-minimal.

Flow: POST /auth/magic {email} creates a single-use token and delivers
it (SMTP when BARK_CLOUD_SMTP_URL is set, server log otherwise).
GET /auth/verify?token=... consumes it and returns a session JWT.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, EmailStr

from bark_monitor_cloud import security
from bark_monitor_cloud.config import get_settings
from bark_monitor_cloud.db import from_iso, iso, utcnow
from bark_monitor_cloud.deps import get_db
from bark_monitor_cloud.mailer import send_magic_link_email

router = APIRouter(prefix="/auth", tags=["auth"])


class MagicLinkRequest(BaseModel):
    # Only the fields the endpoint defines are accepted: smuggling
    # e.g. ``role`` into a body is a 422, never a silent ignore
    # (role is operator-only, set directly in the database).
    model_config = ConfigDict(extra="forbid")

    email: EmailStr


class TokenResponse(BaseModel):
    token: str
    email: str


def _link_base(request: Request) -> str:
    """Origin the link points at: settings override, else the request's.

    The dashboard (SPA) consumes the token at ``/#/verify?token=…``;
    the API route would return raw JSON and burn the single-use token.
    Behind a proxy keep ``BARK_CLOUD_BASE_URL`` in sync with what
    users see.
    """
    configured = get_settings().base_url
    if configured:
        return configured.rstrip("/")
    return str(request.base_url).rstrip("/")


@router.post("/magic", status_code=201)
def request_magic_link(
    body: MagicLinkRequest,
    request: Request,
    connection=Depends(get_db),
) -> dict[str, str]:
    token = security.new_magic_link_token()
    link = f"{_link_base(request)}/#/verify?token={token}"
    expires = security.magic_link_expiry()
    connection.execute(
        "DELETE FROM magic_links WHERE email = ?",
        (body.email.lower(),),
    )
    connection.execute(
        "INSERT INTO magic_links (token, email, created_at, expires_at)"
        " VALUES (?, ?, ?, ?)",
        (token, body.email.lower(), iso(utcnow()), expires),
    )
    connection.commit()
    delivery = send_magic_link_email(body.email.lower(), link)
    return {"status": "sent", "delivery": delivery}


@router.get("/verify", response_model=TokenResponse)
def verify_magic_link(
    token: str,
    connection=Depends(get_db),
) -> TokenResponse:
    row = connection.execute(
        "SELECT * FROM magic_links WHERE token = ?", (token,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="unknown or used link")
    from datetime import datetime, timezone

    now = datetime.now(tz=timezone.utc)
    if from_iso(row["expires_at"]) < now:
        raise HTTPException(status_code=410, detail="link expired")
    email = row["email"]

    connection.execute("DELETE FROM magic_links WHERE token = ?", (token,))
    user_row = connection.execute(
        "SELECT * FROM users WHERE email = ?", (email,)
    ).fetchone()
    if user_row is None:
        connection.execute(
            "INSERT INTO users (email, created_at) VALUES (?, ?)",
            (email, iso(utcnow())),
        )
        user_row = connection.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
    connection.commit()
    return TokenResponse(
        token=security.create_session_token(user_row["id"], email),
        email=email,
    )
