"""Run the cloud Matrix bot: python -m bark_monitor_cloud.scripts.matrix_bot.

Wiring only — the bot itself (commands, notify loop) lives in
``bark_monitor_cloud.matrix_bot``.
"""

import asyncio

import niobot

from bark_monitor_cloud.matrix_bot import CloudBarkMatrixBot


def main() -> None:
    from bark_monitor_cloud.config import get_settings

    settings = get_settings()
    if not settings.matrix_homeserver or not settings.matrix_user_id:
        raise SystemExit(
            "matrix bot misconfigured: set BARK_CLOUD_MATRIX_HOMESERVER and"
            " BARK_CLOUD_MATRIX_USER_ID (and BARK_CLOUD_MATRIX_PASSWORD)"
        )
    bot = CloudBarkMatrixBot(
        homeserver=settings.matrix_homeserver,
        user_id=settings.matrix_user_id,
        password=settings.matrix_password,
        db_path=settings.database_path,
    )

    # The notify loop starts once the bot is logged in and synced.
    @bot._bot.on_event("ready")
    async def _ready(_client: niobot.NioBot) -> None:
        asyncio.create_task(bot.notify_loop())

    bot.run()


if __name__ == "__main__":
    main()
