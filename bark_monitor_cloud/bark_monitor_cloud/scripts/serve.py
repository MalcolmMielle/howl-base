"""Serve the cloud app: python -m bark_monitor_cloud.scripts.serve [host] [port].

Defaults to 127.0.0.1:8000 (the address the dashboard dev proxy
expects). Port priority: CLI argument, then the PORT env var (the PaaS
convention — real environment only, .env never reaches it), then
BARK_CLOUD_PORT from settings (.env included), then 8000.
Production: uvicorn bark_monitor_cloud.main:app behind your own
process manager.

When the Matrix bot is configured (BARK_CLOUD_MATRIX_HOMESERVER,
_USER_ID and _PASSWORD) it starts with the server in a background
thread — same process, same SQLite database, nothing extra to launch.
With a user ID but no password the dashboard still reports the bot
(no "disabled"), and the bot itself waits for the account to exist.
"""

import os
import sys
import threading

DEFAULT_HOST = "127.0.0.1"


def _start_matrix_bot(settings) -> None:
    if not settings.matrix_homeserver or not settings.matrix_user_id:
        print(
            "Matrix bot not configured"
            " (BARK_CLOUD_MATRIX_HOMESERVER / _USER_ID): not started.",
            flush=True,
        )
        return
    if not settings.matrix_password:
        print(
            "Matrix bot account set without BARK_CLOUD_MATRIX_PASSWORD:"
            " the dashboard shows the bot, but it does not run yet.",
            flush=True,
        )
        return

    def _run() -> None:
        from bark_monitor_cloud.scripts.matrix_bot import run_bot

        try:
            run_bot(settings)
        except BaseException:  # noqa: BLE001 — never take the server down
            import traceback

            traceback.print_exc()

    threading.Thread(target=_run, name="matrix-bot", daemon=True).start()


def main() -> None:
    host = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_HOST

    # Import late so --help-style misuse does not touch the DB.
    from bark_monitor_cloud.config import get_settings

    settings = get_settings()

    # Port priority mirrors the module docstring: CLI arg > PORT env
    # var > BARK_CLOUD_PORT (.env included) > the 8000 default.
    if len(sys.argv) > 2:
        port = int(sys.argv[2])
    elif os.environ.get("PORT"):
        port = int(os.environ["PORT"])
    else:
        port = settings.port

    _start_matrix_bot(settings)

    import uvicorn

    uvicorn.run(
        "bark_monitor_cloud.main:app",
        host=host,
        port=port,
        forwarded_allow_ips=settings.forwarded_allow_ips or None,
    )


if __name__ == "__main__":
    main()
