"""Delivery of magic links: log fallback and real SMTP.

Starts a local aiosmtpd relay and asserts the message with the
sign-in link actually arrives — the SMTP path is exercised, not
stubbed.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
    os.environ.pop("BARK_CLOUD_SMTP_URL", None)
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    return TestClient(create_app(str(tmp_path / "test.db")))


class _Relay:
    """aiosmtpd handler collecting every delivered message."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    async def handle_DATA(self, server, session, envelope) -> str:  # noqa: ANN001
        self.messages.append(envelope.content.decode("utf-8", errors="replace"))
        return "250 OK"


def test_delivery_mode_is_log_without_smtp(client: TestClient) -> None:
    response = client.post("/auth/magic", json={"email": "x@y.zz"})
    assert response.status_code == 201
    assert response.json()["delivery"] == "log"


def test_smtp_delivery_sends_real_mail(client: TestClient) -> None:
    aiosmtpd_controller = pytest.importorskip("aiosmtpd.controller")
    from bark_monitor_cloud import config

    relay = _Relay()
    controller = aiosmtpd_controller.Controller(
        relay, hostname="127.0.0.1", port=8025
    )
    controller.start()
    try:
        os.environ["BARK_CLOUD_SMTP_URL"] = "smtp://127.0.0.1:8025?tls=none"
        config.get_settings.cache_clear()

        response = client.post("/auth/magic", json={"email": "x@y.zz"})
        assert response.status_code == 201
        assert response.json()["delivery"] == "smtp"

        # smtplib delivers synchronously: the message is already here.
        assert relay.messages, "no mail arrived at the local relay"
        body = relay.messages[0]
        assert "/#/verify?token=" in body, body[:200]
        assert "x@y.zz" in body, body[:200]
    finally:
        controller.stop()
        os.environ.pop("BARK_CLOUD_SMTP_URL", None)
        config.get_settings.cache_clear()
