"""Serve the built React dashboard from the FastAPI app.

The dashboard (Vite build output in ``bark_monitor_cloud/dashboard/dist``)
is served at the site root, with an SPA fallback so client-side hash
routes and hard loads both work. Like ``site/``, dist/ is rebuilt and
force-added by the pre-commit hook (.githooks/pre-commit) whenever
dashboard sources are committed, and CI rebuilds clean and diffs against
the committed bundle to catch stale pushes; without it (API-only dev,
tests) the app mounts nothing and every path stays a 404 — the same
behaviour as before the dashboard existed.

API routes are unaffected: routers are registered before this mount, so
they always match first.
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

DASHBOARD_DIR = Path(__file__).resolve().parents[1] / "dashboard" / "dist"


def mount_dashboard(app: FastAPI) -> bool:
    """Mount the built dashboard if it exists. Returns whether it did.

    Call after all API routers are registered: anything not matched by
    the API falls through to the static SPA files.
    """
    if not (DASHBOARD_DIR / "index.html").is_file():
        return False

    app.mount(
        "/assets",
        StaticFiles(directory=DASHBOARD_DIR / "assets"),
        name="dashboard-assets",
    )

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:
        """SPA fallback: known files served as-is, everything else
        gets the app shell (hash routes like /#/today resolve client
        side, and a hard load of any path lands in the app)."""
        candidate = DASHBOARD_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(DASHBOARD_DIR / "index.html")

    return True
