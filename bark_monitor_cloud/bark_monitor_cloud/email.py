"""Magic-link delivery: SMTP when configured, console log otherwise.

``BARK_CLOUD_SMTP_URL`` (``smtp://user:pass@host:587``) enables real
delivery. The ``tls`` query picks the mode: ``starttls`` (default on
587), ``ssl`` (465), ``none`` (local relay / tests). Without a URL the
link is printed to the server log; the response of POST /auth/magic
reports which happened, so the dashboard can tell users the truth.
"""

import smtplib
from email.message import EmailMessage
from urllib.parse import urlparse

from bark_monitor_cloud.config import get_settings


def _parse_smtp_url(url: str) -> tuple[str, int, str, str, str] | None:
    """Parse smtp://user:pass@host:port[?tls=…] into connection parts.

    Returns (host, port, username, password, tls) where tls is one of
    "starttls" | "ssl" | "none". Bad URLs return None -> log fallback.
    """
    parsed = urlparse(url)
    if parsed.scheme != "smtp" or not parsed.hostname:
        return None
    port = parsed.port or 587
    query_tls = ""
    if "tls=none" in (parsed.query or ""):
        query_tls = "none"
    elif "tls=ssl" in (parsed.query or ""):
        query_tls = "ssl"
    elif "tls=starttls" in (parsed.query or ""):
        query_tls = "starttls"
    if not query_tls:
        query_tls = "ssl" if port == 465 else "starttls"
    return (
        parsed.hostname,
        port,
        parsed.username or "",
        parsed.password or "",
        query_tls,
    )


def send_magic_link_email(email: str, link: str) -> str:
    """Deliver ``link`` to ``email``; returns the delivery mode.

    "smtp": handed to the configured relay. "log": dev fallback,
    printed to the server log.
    """
    url = get_settings().smtp_url
    parts = _parse_smtp_url(url) if url else None
    if parts is not None:
        _smtp_send(email, link, parts)
        return "smtp"
    print(f"[magic-link] {email}: {link}")  # noqa: T201
    return "log"


def smtp_configured() -> bool:
    """True when ``BARK_CLOUD_SMTP_URL`` parses into a usable relay."""
    return _parse_smtp_url(get_settings().smtp_url) is not None


def deliver_message(message: EmailMessage) -> None:
    """Send one prepared email through the configured relay.

    Raises on any SMTP failure — callers decide how to surface it.
    """
    parts = _parse_smtp_url(get_settings().smtp_url)
    if parts is None:
        raise RuntimeError("BARK_CLOUD_SMTP_URL is not configured")
    _smtp_send_message(message, parts)


def _smtp_send(email: str, link: str, parts: tuple[str, int, str, str, str]) -> None:
    settings = get_settings()
    message = EmailMessage()
    message["To"] = email
    message["From"] = settings.smtp_from
    message["Subject"] = "Your bark monitor sign-in link"
    message.set_content(
        "Hello,\n\n"
        "Click to sign in to your bark monitor dashboard:\n\n"
        f"{link}\n\n"
        "The link works once and expires in 30 minutes.\n\n"
        "If you did not request it, ignore this email.\n"
    )
    _smtp_send_message(message, parts)


def _smtp_send_message(
    message: EmailMessage, parts: tuple[str, int, str, str, str]
) -> None:
    """Deliver a prepared EmailMessage through the configured relay."""
    host, port, username, password, tls = parts
    if tls == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=10)
    else:
        server = smtplib.SMTP(host, port, timeout=10)
    try:
        if tls == "starttls":
            server.starttls()
        if username:
            server.login(username, password)
        server.send_message(message)
    finally:
        server.quit()
