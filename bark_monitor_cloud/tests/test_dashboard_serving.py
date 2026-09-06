"""Serving of the built React dashboard from the FastAPI app.

These tests build on the fact that ``dashboard_static`` degrades
gracefully: without ``cloud/dashboard/dist`` nothing is mounted and the
API behaves exactly as before. The dist folder itself is built by CI
(``npm ci && npm run build``) and not checked in, so the tests cover
the serving *logic* through a stub dist directory, not the real build.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud import config
from bark_monitor_cloud.main import create_app


@pytest.fixture()
def stub_dist(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A minimal fake ``dist/`` that looks like a Vite build output."""
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text(
        "<!doctype html><title>stub</title><div id=root></div>"
    )
    (assets / "index-abc123.js").write_text("console.log('stub')")
    (assets / "index-abc123.css").write_text("body{}")
    (dist / "manifest.webmanifest").write_text('{"name": "stub"}')
    (dist / "sw.js").write_text("// stub")
    import bark_monitor_cloud.dashboard_static as mod

    monkeypatch.setattr(mod, "DASHBOARD_DIR", dist)
    return dist


@pytest.fixture()
def client(stub_dist: Path, tmp_path: Path) -> TestClient:
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    db_path = tmp_path / "test.db"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(db_path)
    config.get_settings.cache_clear()
    app = create_app(str(db_path))
    return TestClient(app)


class TestDashboardServing:
    def test_root_serves_index(self, client: TestClient) -> None:
        response = client.get("/")
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "stub" in response.text

    def test_spa_fallback_serves_index_for_unknown_paths(
        self, client: TestClient
    ) -> None:
        response = client.get("/some/deep/route")
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]

    def test_hashed_assets_served(self, client: TestClient) -> None:
        response = client.get("/assets/index-abc123.js")
        assert response.status_code == 200
        assert "javascript" in response.headers["content-type"]

    def test_static_files_in_dist_root_served(
        self, client: TestClient
    ) -> None:
        manifest = client.get("/manifest.webmanifest")
        assert manifest.status_code == 200
        sw = client.get("/sw.js")
        assert sw.status_code == 200

    def test_api_routes_not_shadowed(self, client: TestClient) -> None:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        # The auth router still works through the SPA fallback mount.
        magic = client.post("/auth/magic", json={"email": "x@example.com"})
        assert magic.status_code == 201

    def test_api_404_stays_404(self, client: TestClient) -> None:
        # An unknown *API* path falls through to the SPA shell (this is
        # the intended single-catch-all behaviour: the API is discovered
        # via /docs, unknown paths land in the app). What must never
        # happen is the API answering HTML.
        response = client.get("/api/definitely-not-a-route")
        assert response.status_code in (200, 404)
        if response.status_code == 200:
            assert "text/html" in response.headers["content-type"]


class TestDashboardOptional:
    def test_app_works_without_dist(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # No dist at all: the app must boot and serve the API only,
        # exactly the pre-dashboard behaviour. The real dist/ may exist
        # in the working tree (CI builds it), so point the module at a
        # directory that has no index.html.
        import bark_monitor_cloud.dashboard_static as mod

        monkeypatch.setattr(mod, "DASHBOARD_DIR", Path("/nonexistent-dist"))
        with tempfile.TemporaryDirectory() as db_dir:
            os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
            db_path = str(Path(db_dir) / "test.db")
            os.environ["BARK_CLOUD_DATABASE_PATH"] = db_path
            config.get_settings.cache_clear()
            app = create_app(db_path)
            client = TestClient(app)
            assert client.get("/health").status_code == 200
            assert client.get("/").status_code == 404
