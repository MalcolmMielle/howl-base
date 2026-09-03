"""Serve the cloud app: python -m bark_monitor_cloud [host] [port].

Defaults to 127.0.0.1:8000 (the address the dashboard dev proxy
expects); PORT is honoured as the default port for PaaS platforms.
Production: uvicorn bark_monitor_cloud.main:app behind your own
process manager.
"""

from __future__ import annotations

import os
import sys

DEFAULT_HOST = "127.0.0.1"


def main() -> None:
    host = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_HOST
    port = int(
        sys.argv[2]
        if len(sys.argv) > 2
        else os.environ.get("PORT", "8000")
    )

    # Import late so --help-style misuse does not touch the DB.
    from bark_monitor_cloud.config import get_settings

    settings = get_settings()

    import uvicorn

    uvicorn.run(
        "bark_monitor_cloud.main:app",
        host=host,
        port=port,
        forwarded_allow_ips=settings.forwarded_allow_ips or None,
    )


if __name__ == "__main__":
    main()
