"""The cloud-side Matrix bot: one account serving every hosted user.

Run via ``python -m bark_monitor_cloud.scripts.matrix_bot`` (it shares
the cloud's SQLite database — run it on the same host as the API
server).

Configured with ``BARK_CLOUD_MATRIX_HOMESERVER`` / ``_USER_ID`` /
``_PASSWORD`` — one operator-owned account (e.g. on a self-hosted
Tuwunel), not one per user. Users register by DMing the bot:

    !register <pairing code from the dashboard>

The DM then becomes their notification channel (bark summaries,
coalesced by ``BARK_CLOUD_MATRIX_NOTIFY_MIN_INTERVAL_SECONDS``) and
their control surface:

    !stop, !start, !pause, !unpause  (optionally with a device name)
    !status                          (from cloud state, no round-trip)

Control travels through the ``commands`` table; the device applies it
via the long-poll in ``GET /devices/commands``. See
``matrix_store.py`` for the persistence layer and ``VeryBarkMatrixBot``
in the device package for the standalone (self-hosted, no-cloud) bot
this replaces for hosted users.
"""

import asyncio
import sys

import niobot

from bark_monitor_cloud import matrix_store
from bark_monitor_cloud.db import init_db, utcnow


class CloudBarkMatrixBot:
    def __init__(self, homeserver: str, user_id: str, password: str, db_path: str):
        self._bot = niobot.NioBot(
            homeserver=homeserver,
            user_id=user_id,
            command_prefix="!",
            ignore_self=True,
        )
        self._password = password
        self._db = init_db(db_path)

        for name, callback in (
            ("register", self.register),
            ("stop", self.stop),
            ("start", self.start),
            ("pause", self.pause),
            ("unpause", self.unpause),
            ("status", self.status),
            # No "help": nio-bot ships a default help command that
            # lists everything registered above.
        ):
            self._bot.add_command(niobot.Command(name=name, callback=callback))

        self._bot.add_command(
            niobot.Command(name="start_recorder", callback=self.start)
        )
        self._bot.add_command(
            niobot.Command(name="stop_recorder", callback=self.stop)
        )

    def run(self) -> None:
        self._bot.run(password=self._password)

    # -- helpers ------------------------------------------------------------

    def _user(self, ctx: niobot.Context) -> dict | None:
        return matrix_store.user_by_matrix_id(self._db, ctx.message.sender)

    async def _send(self, room_id: str, text: str) -> None:
        await self._bot.send_message(room_id, text)

    # -- commands -----------------------------------------------------------

    async def register(self, ctx: niobot.Context, *, code: str = "") -> None:
        code = code.strip()
        if not code:
            await ctx.respond(
                "Send `!register <pairing code>` with a pairing code from"
                " the dashboard (\"New pairing code\" on your device)."
            )
            return
        try:
            user = matrix_store.link_by_pairing_code(
                self._db, code, ctx.message.sender, ctx.room.room_id
            )
        except matrix_store.MatrixLinkError:
            await ctx.respond(
                "Unknown pairing code. Generate a fresh one on the dashboard"
                " (\"New pairing code\" on your device) and try again."
            )
            return
        await ctx.respond(
            f"Registered {user['email']}. Bark notifications and recorder"
            " control now go to this chat."
        )

    async def stop(self, ctx: niobot.Context, *, device: str = "") -> None:
        await self._control(ctx, "stop", device)

    async def start(self, ctx: niobot.Context, *, device: str = "") -> None:
        await self._control(ctx, "start", device)

    async def pause(self, ctx: niobot.Context, *, device: str = "") -> None:
        await self._control(ctx, "pause", device)

    async def unpause(self, ctx: niobot.Context, *, device: str = "") -> None:
        await self._control(ctx, "unpause", device)

    async def _control(
        self, ctx: niobot.Context, command: str, device: str
    ) -> None:
        user = self._user(ctx)
        if user is None:
            await ctx.respond("Not registered. Send `!register <pairing code>` first.")
            return
        device_name = device.strip() or None
        try:
            names = matrix_store.enqueue_command(
                self._db, user["id"], command, device_name
            )
        except matrix_store.MatrixLinkError as error:
            await ctx.respond(str(error))
            return
        await ctx.respond(
            f"{command} queued for: {', '.join(names)}. The device applies it"
            " when it checks in — usually within a second, or on reconnect"
            " if it was offline (queued commands expire after"
            " BARK_CLOUD_COMMAND_TTL_SECONDS)."
        )

    async def status(self, ctx: niobot.Context) -> None:
        user = self._user(ctx)
        if user is None:
            await ctx.respond(
                "Not registered. Send `!register <pairing code>` first."
            )
            return
        await ctx.respond(matrix_store.status_text(self._db, user["id"], utcnow()))

    # -- notifications ------------------------------------------------------

    async def notify_loop(self) -> None:
        """Send coalesced bark summaries; runs as a task on the bot loop."""
        from bark_monitor_cloud.config import get_settings

        settings = get_settings()
        min_interval = settings.matrix_notify_min_interval_seconds
        while True:
            try:
                pending = matrix_store.pending_notifications(
                    self._db, utcnow(), min_interval
                )
                for item in pending:
                    await self._send(item["room_id"], item["message"])
                    matrix_store.mark_notified(
                        self._db, item["user_id"], item["cursor"], utcnow()
                    )
            except Exception as error:  # noqa: BLE001
                print(f"[matrix-bot] notify loop error: {error}", file=sys.stderr)
            await asyncio.sleep(settings.matrix_notify_interval_seconds)
