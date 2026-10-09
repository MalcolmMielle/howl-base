"""Settings via environment variables (12-factor, PaaS-friendly).

Real environment variables win; ``bark_monitor_cloud/.env`` (gitignored,
next to this package) provides local defaults so a dev server starts
with the SMTP relay and a persistent secret key without exporting
anything.
"""

import os
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

_DOTENV = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    # Empty secret generates one at startup (dev only) and logs a
    # warning: production must set it explicitly.
    secret_key: str = ""
    # SQLite file location: empty anchors to ~/.howlbase (see
    # _anchor_database_path); tildes in explicit values are expanded.
    database_path: str = ""
    magic_link_ttl_minutes: int = 30
    device_token_bytes: int = 32
    pairing_code_ttl_minutes: int = 60
    # Free-tier history window on the cloud mirror (days). 0 disables
    # pruning entirely (self-hosters keep everything); the hosted
    # free tier ships with the product default, 3 days.
    free_tier_retention_days: int = 3
    # Where users land when they hit a free-tier limit: the cloud's
    # own mailing waitlist by default (public email form at
    # /#/waitlist, stored in the waitlist table, owner-readable).
    # Set this to an external signup page (a hosted mailing list) to
    # use that instead.
    waitlist_url: str = ""
    # SMTP relay for magic links; empty = print to log (dev).
    smtp_url: str = ""
    smtp_from: str = "bark monitor <noreply@bark-monitor.cloud>"
    # Brevo (Sendinblue) SMTP relay: with the account's SMTP key and
    # login (both from the Brevo console) the SMTP URL is built
    # automatically — smtp_url, when set, wins.
    brevo_smtp_key: str = ""
    brevo_smtp_login: str = ""
    # Base URL for links in emails; empty keeps the request host.
    base_url: str = ""
    # Port serve.py listens on. serve.py's own order still wins:
    # CLI argument, then the PORT env var (PaaS convention — real
    # environment only, .env values never reach it), then this.
    port: int = 8000
    # Sent when the app runs behind a reverse proxy (Fly/Railway).
    forwarded_allow_ips: str = ""
    # Audio storage: "" = local disk under the DB folder, "r2" for
    # Cloudflare R2 (S3-compatible) behind SigV4 presigned URLs.
    audio_storage: str = ""
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket: str = ""
    r2_public_base: str = ""
    # Lifetime of presigned R2 upload/download URLs (seconds).
    r2_presign_ttl_seconds: int = 15 * 60
    # Matrix bot (run `python -m bark_monitor_cloud.scripts.matrix_bot`):
    # one bot account serves every hosted user. Empty homeserver
    # disables the bot. Users register by DMing it
    # `!register <pairing code>`.
    matrix_homeserver: str = ""
    matrix_user_id: str = ""
    matrix_password: str = ""
    # Minimum seconds between bark notifications per user (coalescing:
    # a barking dog emits many events; the bot summarizes instead of
    # spamming one message per event).
    matrix_notify_min_interval_seconds: int = 300
    # How often the bot checks for new bark events to summarize —
    # the latency floor on a notification (seconds).
    matrix_notify_interval_seconds: float = 10.0
    # Recorder commands older than this are dropped unfetched when the
    # device asks (a stop queued while the Pi was offline must not
    # silently fire hours later).
    command_ttl_seconds: int = 600
    # Email digests: a background loop sends each enabled user one
    # summary per day at their own local hour (users.email_digest_hour
    # / email_digest_tz, set from the dashboard). This is how often
    # the loop checks who is due (seconds) — the latency floor on a
    # digest.
    email_digest_check_interval_seconds: float = 300.0
    # BARK_CLOUD_NO_DOTENV=1 ignores the .env file (tests stay
    # hermetic; a deployment with real env vars doesn't need it).
    model_config = {
        "env_prefix": "BARK_CLOUD_",
        "env_file": None if os.environ.get("BARK_CLOUD_NO_DOTENV") else _DOTENV,
    }

    @field_validator("database_path", mode="after")
    @classmethod
    def _anchor_database_path(cls, value: str) -> str:
        """Anchor the default DB to ~/.howlbase, not the cwd.

        Empty anchors to ~/.howlbase/bark_monitor_cloud.db (directory
        created on demand) — a cwd-relative default made the served DB
        depend on the launch directory. Tildes in explicit values are
        expanded.
        """
        if value:
            return str(Path(value).expanduser())
        default_db = Path.home() / ".howlbase" / "bark_monitor_cloud.db"
        default_db.parent.mkdir(parents=True, exist_ok=True)
        return str(default_db)

    @model_validator(mode="after")
    def _build_brevo_smtp_url(self) -> "Settings":
        """smtp_url, when set, wins; otherwise build it from the Brevo parts."""
        if not self.smtp_url and self.brevo_smtp_key:
            if not self.brevo_smtp_login:
                print(  # noqa: T201
                    "WARNING: BARK_CLOUD_BREVO_SMTP_KEY set without"
                    " BARK_CLOUD_BREVO_SMTP_LOGIN — no SMTP URL can be built."
                )
            else:
                # One line in .env instead of a URL to copy together: the
                # relay's host/port/TLS are constants of the service. The
                # login may contain "@" (it usually does) — the parser in
                # mailer.py splits userinfo at the last "@".
                self.smtp_url = (
                    f"smtp://{self.brevo_smtp_login}:{self.brevo_smtp_key}"
                    "@smtp-relay.brevo.com:587"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if not settings.secret_key:
        # ruff: noqa: T201
        print(
            "WARNING: BARK_CLOUD_SECRET_KEY not set; generated one is "
            "ephemeral (sessions reset on restart). Dev only."
        )
    return settings
