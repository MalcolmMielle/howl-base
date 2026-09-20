"""Settings via environment variables (12-factor, PaaS-friendly)."""

from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Empty secret generates one at startup (dev only) and logs a
    # warning: production must set it explicitly.
    secret_key: str = ""
    database_path: str = "bark_monitor_cloud.db"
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
    # Base URL for links in emails; empty keeps the request host.
    base_url: str = ""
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
    model_config = {"env_prefix": "BARK_CLOUD_"}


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
