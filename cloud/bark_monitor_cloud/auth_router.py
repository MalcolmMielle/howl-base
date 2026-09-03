"""Magic-link email authentication: passwordless, GDPR-minimal.

Flow: POST /auth/magic {email} creates a single-use token and
"emails" it (console log in dev; SMTP adapter in production).
GET /auth/verify?token=... consumes it and returns a session JWT.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr

from . import security
from .db import from_iso, iso, utcnow
from .deps import get_db

router = APIRouter(prefix="/auth", tags=["auth"])


class MagicLinkRequest(BaseModel):
    email: EmailStr


class TokenResponse(BaseModel):
    token: str
    email: str


def send_magic_link_email(email: str, link: str) -> None:
    """Deliver the magic link.

    Dev: printed to the log. Production: the SMTP/ZeptoMail adapter
    plugs in here (Phase 2e); the rest of the flow is unchanged.
    """
    print(f"[magic-link] {email}: {link}")  # noqa: T201


@router.post("/magic", status_code=201)
def request_magic_link(
    body: MagicLinkRequest,
    connection=Depends(get_db),
) -> dict[str, str]:
    token = security.new_magic_link_token()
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
    send_magic_link_email(body.email.lower(), f"/auth/verify?token={token}")
    return {"status": "sent"}


@router.get("/verify", response_model=TokenResponse)
def verify_magic_link(
    token: str,
    connection=Depends(get_db),
) -> TokenResponse:
    row = connection.execute(
        "SELECT * FROM magic_links WHERE token = ?", (token,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="unknown token")
    if from_iso(row["expires_at"]) < utcnow():
        connection.execute("DELETE FROM magic_links WHERE token = ?", (token,))
        connection.commit()
        raise HTTPException(status_code=410, detail="token expired")

    email = row["email"]
    connection.execute("DELETE FROM magic_links WHERE token = ?", (token,))
    user = connection.execute(
        "SELECT * FROM users WHERE email = ?", (email,)
    ).fetchone()
    if user is None:
        connection.execute(
            "INSERT INTO users (email, tier, created_at) VALUES (?, 'free', ?)",
            (email, iso(utcnow())),
        )
        user = connection.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
    connection.commit()

    return TokenResponse(
        token=security.create_session_token(int(user["id"]), user["email"]),
        email=user["email"],
    )
