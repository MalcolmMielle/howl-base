"""Application factory: builds the FastAPI app and wires the database."""

# ruff: noqa: E402

if __package__ in (None, ""):
    # Direct file run (`python bark_monitor_cloud/main.py`): without
    # package context `bark_monitor_cloud` is not importable, so the
    # imports below would die with a cryptic ModuleNotFoundError.
    # Give the real answer instead.
    raise SystemExit(
        "This is a package; run the server with one of:\n"
        "  python -m bark_monitor_cloud.scripts.serve"
        "  (dev: 127.0.0.1:8000)\n"
        "  python -m bark_monitor_cloud.scripts.serve 0.0.0.0 8080\n"
        "  uvicorn bark_monitor_cloud.main:app --port 8000\n"
        "Dashboard UI: see cloud/dashboard/README.md"
    )

from pathlib import Path

import asyncio
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI

from bark_monitor_cloud.auth_router import router as auth_router
from bark_monitor_cloud.audio import build_audio_storage
from bark_monitor_cloud.billing_router import router as billing_router
from bark_monitor_cloud.dashboard_router import router as dashboard_router
from bark_monitor_cloud.evidence_router import router as evidence_router
from bark_monitor_cloud.dashboard_static import mount_dashboard
from bark_monitor_cloud.db import init_db
from bark_monitor_cloud.devices_router import router as devices_router
from bark_monitor_cloud.email_router import router as email_router
from bark_monitor_cloud.ingest_router import router as ingest_router
from bark_monitor_cloud.matrix_router import router as matrix_router
from bark_monitor_cloud.payments import FakeProvider, MollieProvider, PaymentError
from bark_monitor_cloud import retention


async def _digest_loop(app: FastAPI) -> None:
    """Periodically send due email digests (per-user local hour)."""
    from bark_monitor_cloud import email_notifier
    from bark_monitor_cloud.config import get_settings

    interval = get_settings().email_digest_check_interval_seconds
    while True:
        await asyncio.sleep(interval)
        try:
            email_notifier.send_due_digests(app.state.db)
        except Exception as error:  # noqa: BLE001 - the loop must survive
            print(f"[email-notify] digest loop error: {error}", file=sys.stderr)
            # send_due_digests may have died between its UPDATE and
            # its commit; this loop runs on the event-loop thread, so
            # the rollback targets the same thread-local connection
            # (same discipline as deps.get_db does per request).
            app.state.db.rollback()


def create_app(db_path: str | None = None) -> FastAPI:
    """Build the app. `db_path` overrides the setting (tests)."""
    from bark_monitor_cloud.config import get_settings

    settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        digests = asyncio.create_task(_digest_loop(app))
        try:
            yield
        finally:
            digests.cancel()
            await asyncio.gather(digests, return_exceptions=True)

    app = FastAPI(
        title="bark-monitor-cloud",
        version="0.1.0",
        description="Hosted dashboard API for bark_monitor devices",
        lifespan=lifespan,
    )
    resolved = db_path or settings.database_path
    app.state.db = init_db(resolved)

    # Billing: the configured PaymentProvider (fake by default — no
    # network, upgrade journey fully exercisable; "mollie" for real
    # payments).
    if settings.payment_provider == "mollie":
        if not settings.base_url:
            # Mollie needs a public origin for webhook_url and the
            # browser redirect; a request-host fallback yields
            # localhost URLs it cannot reach. Fail fast at startup.
            raise SystemExit(
                "billing misconfigured: BARK_CLOUD_PAYMENT_PROVIDER=mollie"
                " requires BARK_CLOUD_BASE_URL (public origin for the"
                " webhook and checkout redirect)"
            )
        try:
            app.state.payments = MollieProvider()
        except PaymentError as error:
            raise SystemExit(f"billing misconfigured: {error}") from error
    else:
        fake = FakeProvider()
        fake.set_base_url("")  # checkout URLs become app-relative paths
        app.state.payments = fake

    # Audio storage: local disk (default) or R2 when configured.
    app.state.audio = build_audio_storage(resolved)

    # Free-tier retention: prune old events for free users on startup
    # (the pruner also runs per push; 0 disables both).
    pruned = 0
    if settings.free_tier_retention_days > 0:
        connection = app.state.db.execute("SELECT * FROM users").fetchall()
        for user in connection:
            pruned += retention.prune_user(app.state.db, dict(user))
    if pruned:
        print(f"[bark-cloud] retention: pruned {pruned} old events", flush=True)

    # Startup visibility: a fresh/empty DB after an accidental rm or a
    # path typo would otherwise be silent — print what we are serving.
    users = app.state.db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    devices = app.state.db.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
    events = app.state.db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    db_file = Path(resolved).resolve()
    print(
        f"[bark-cloud] db: {db_file} "
        f"(users={users} devices={devices} events={events})",
        flush=True,
    )

    app.include_router(auth_router)
    app.include_router(devices_router)
    app.include_router(ingest_router)
    app.include_router(dashboard_router)
    app.include_router(matrix_router)
    app.include_router(email_router)
    app.include_router(billing_router)
    app.include_router(evidence_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # Dashboard last: its SPA catch-all must not shadow any API route.
    mount_dashboard(app)

    return app


app = create_app()


if __name__ == "__main__" and __package__:
    # `python -m bark_monitor_cloud.main`: same runner as the scripts.
    from bark_monitor_cloud.scripts.serve import main

    main()
