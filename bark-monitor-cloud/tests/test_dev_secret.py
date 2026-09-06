"""Session behaviour when BARK_CLOUD_SECRET_KEY is unset (dev mode).

Regression test: ``security._secret()`` used to generate a *fresh*
random secret on every call when no key was configured, so a session
JWT was signed with one key and verified with another — every
authenticated request 401'd immediately after /auth/verify. The
ephemeral fallback must be stable for the process lifetime.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud.main import create_app
from bark_monitor_cloud import security


@pytest.fixture()
def no_secret_client(tmp_path: Path) -> TestClient:
    # The dev configuration: NO BARK_CLOUD_SECRET_KEY in the env.
    os.environ.pop("BARK_CLOUD_SECRET_KEY", None)
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    security._EPHEMERAL_SECRET = None  # reset between tests
    return TestClient(create_app(str(tmp_path / "test.db")))


def test_session_survives_without_configured_secret(
    no_secret_client: TestClient,
) -> None:
    # Full journey with no secret configured: magic link -> verify ->
    # authenticated call. This is exactly the dev setup.
    import sqlite3

    magic = no_secret_client.post("/auth/magic", json={"email": "dev@x.y"})
    assert magic.status_code == 201

    conn = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
    token = conn.execute(
        "SELECT token FROM magic_links WHERE email = ?", ("dev@x.y",)
    ).fetchone()[0]
    conn.close()

    verify = no_secret_client.get("/auth/verify", params={"token": token})
    assert verify.status_code == 200, verify.text
    session = verify.json()["token"]

    devices = no_secret_client.get(
        "/devices", headers={"Authorization": f"Bearer {session}"}
    )
    assert devices.status_code == 200, devices.text
    assert devices.json() == []

    # The same JWT must keep working on a later call (second request,
    # new _secret() invocation).
    again = no_secret_client.get(
        "/devices", headers={"Authorization": f"Bearer {session}"}
    )
    assert again.status_code == 200, again.text


def test_ephemeral_secret_is_stable_per_process() -> None:
    # Directly pin the underlying behaviour: two calls, one secret.
    os.environ.pop("BARK_CLOUD_SECRET_KEY", None)
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    security._EPHEMERAL_SECRET = None
    first = security._secret()
    second = security._secret()
    assert first == second
    assert len(first) == 64  # token_hex(32)

    # Restoring a configured key must take precedence again.
    os.environ["BARK_CLOUD_SECRET_KEY"] = "configured-test-secret"
    config.get_settings.cache_clear()
    assert security._secret() == "configured-test-secret"
    os.environ.pop("BARK_CLOUD_SECRET_KEY", None)
    config.get_settings.cache_clear()
    security._EPHEMERAL_SECRET = None
