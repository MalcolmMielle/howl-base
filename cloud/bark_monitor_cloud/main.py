"""Application factory: builds the FastAPI app and wires the database."""

from __future__ import annotations

from fastapi import FastAPI

from .auth_router import router as auth_router
from .dashboard_router import router as dashboard_router
from .db import init_db
from .devices_router import router as devices_router
from .ingest_router import router as ingest_router


def create_app(db_path: str | None = None) -> FastAPI:
    """Build the app. `db_path` overrides the setting (tests)."""
    from .config import get_settings

    settings = get_settings()
    app = FastAPI(
        title="bark-monitor-cloud",
        version="0.1.0",
        description="Hosted dashboard API for bark_monitor devices",
    )
    app.state.db = init_db(db_path or settings.database_path)

    app.include_router(auth_router)
    app.include_router(devices_router)
    app.include_router(ingest_router)
    app.include_router(dashboard_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
