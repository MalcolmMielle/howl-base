"""Settings via environment variables (12-factor, PaaS-friendly)."""

from __future__ import annotations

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
    # 0 disables the free-tier retention pruner (dev default).
    free_tier_retention_days: int = 0
    # SMTP relay for magic links; empty = print to log (dev).
    smtp_url: str = ""
    smtp_from: str = "bark monitor <noreply@bark-monitor.cloud>"
    # Base URL for links in emails; empty keeps the request host.
    base_url: str = ""
    # Sent when the app runs behind a reverse proxy (Fly/Railway).
    forwarded_allow_ips: str = ""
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
