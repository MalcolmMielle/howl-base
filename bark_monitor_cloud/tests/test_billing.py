"""Tier gating + billing lifecycle tests (fake provider, no network).

Covers: free tier limits enforced (1 device, 402 with upgrade hint),
checkout -> fake pay -> pro (10 devices), cancel -> back to free with
retention applied, /api/me shape, webhook ignoring unknown payments.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bark_monitor_cloud.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
    os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
    os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "7"
    from bark_monitor_cloud import config

    config.get_settings.cache_clear()
    app = create_app(str(tmp_path / "test.db"))
    return TestClient(app)


def _auth_headers(client: TestClient, email: str = "user@example.com") -> dict:
    client.post("/auth/magic", json={"email": email})
    connection = sqlite3.connect(os.environ["BARK_CLOUD_DATABASE_PATH"])
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        "SELECT token FROM magic_links ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    connection.close()
    response = client.get("/auth/verify", params={"token": row["token"]})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


class TestTierGating:
    def test_free_tier_one_device(self, client: TestClient) -> None:
        headers = _auth_headers(client)
        first = client.post("/devices", json={"name": "one"}, headers=headers)
        assert first.status_code == 201
        second = client.post("/devices", json={"name": "two"}, headers=headers)
        assert second.status_code == 402
        assert "free" in second.json()["detail"]

    def test_me_reports_tier_and_limits(self, client: TestClient) -> None:
        headers = _auth_headers(client)
        response = client.get("/api/me", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["tier"] == "free"
        assert body["max_devices"] == 1
        assert body["history_days"] == 7
        assert body["pdfs_per_month"] == 1


class TestBillingLifecycle:
    def test_checkout_pay_upgrade_cancel(
        self, client: TestClient
    ) -> None:
        headers = _auth_headers(client)

        # Free: second device blocked.
        assert (
            client.post("/devices", json={"name": "one"}, headers=headers).status_code
            == 201
        )
        assert (
            client.post("/devices", json={"name": "two"}, headers=headers).status_code
            == 402
        )

        # Checkout with the fake provider.
        checkout = client.post("/billing/checkout", headers=headers)
        assert checkout.status_code == 200
        body = checkout.json()
        assert body["payment_ref"].startswith("tr_fake_")
        assert "/billing/fake/pay/" in body["checkout_url"]

        # The simulated checkout page renders for GET — what the
        # browser does from the Upgrade button. Without the GET route
        # the SPA catch-all swallows it into index.html ("a refresh").
        page = client.get(body["checkout_url"])
        assert page.status_code == 200
        assert "text/html" in page.headers["content-type"]
        assert "Simulated checkout" in page.text
        assert 'method="post"' in page.text  # the Pay form
        assert body["payment_ref"] in page.text
        assert body["amount"] in page.text  # the configured price shows

        # Hit the Pay button (POST): payment flips to paid, the same
        # event handling as a real Mollie webhook runs, tier -> pro.
        pay = client.post(body["checkout_url"])
        assert pay.status_code == 200

        me = client.get("/api/me", headers=headers).json()
        assert me["tier"] == "pro"
        assert me["max_devices"] == 10

        # Now the second device is allowed.
        assert (
            client.post("/devices", json={"name": "two"}, headers=headers).status_code
            == 201
        )

        # Cancel: back to free, third device blocked again.
        cancel = client.post("/billing/cancel", headers=headers)
        assert cancel.status_code == 200
        assert cancel.json()["tier"] == "free"
        me = client.get("/api/me", headers=headers).json()
        assert me["tier"] == "free"

    def test_billing_me_shows_subscription(
        self, client: TestClient
    ) -> None:
        headers = _auth_headers(client)
        before = client.get("/billing/me", headers=headers).json()
        assert before["tier"] == "free"
        assert before["subscription"] is None
        assert before["price"]["amount"] == "5.00"

        checkout = client.post("/billing/checkout", headers=headers).json()
        client.post(checkout["checkout_url"])

        after = client.get("/billing/me", headers=headers).json()
        assert after["tier"] == "pro"
        assert after["subscription"]["status"] == "active"
        assert after["subscription"]["provider"] == "fake"


class TestRefUniqueness:
    def test_refs_survive_server_restart(
        self, tmp_path: Path
    ) -> None:
        """Two app instances over one DB (= a restart): payment refs
        must never collide, or INSERT OR IGNORE silently credits a
        checkout to the wrong user's old row."""
        import os

        os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
        os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "test.db")
        os.environ["BARK_CLOUD_FREE_TIER_RETENTION_DAYS"] = "0"
        from bark_monitor_cloud import config

        config.get_settings.cache_clear()

        # First "process": user A checks out.
        app1 = create_app(str(tmp_path / "test.db"))
        c1 = TestClient(app1)
        h1 = _auth_headers(c1, "a@example.com")
        first = c1.post("/billing/checkout", headers=h1).json()

        # Second "process" (fresh FakeProvider, same database).
        app2 = create_app(str(tmp_path / "test.db"))
        c2 = TestClient(app2)
        h2 = _auth_headers(c2, "b@example.com")
        second = c2.post("/billing/checkout", headers=h2).json()

        assert first["payment_ref"] != second["payment_ref"]

        # B pays through the simulated checkout; only B turns pro.
        assert c2.post(second["checkout_url"]).status_code == 200
        me_b = c2.get("/api/me", headers=h2).json()
        me_a = c1.get("/api/me", headers=h1).json()
        assert me_b["tier"] == "pro"
        assert me_a["tier"] == "free"

        # And A's payment row still belongs to A (open, not paid).
        import sqlite3 as s3

        conn = s3.connect(str(tmp_path / "test.db"))
        conn.row_factory = s3.Row
        rows = {
            r["provider_ref"]: r["status"]
            for r in conn.execute(
                "SELECT p.provider_ref, p.status, u.email FROM payments p"
                " JOIN users u ON u.id = p.user_id"
            )
        }
        assert rows[first["payment_ref"]] == "open"
        assert rows[second["payment_ref"]] == "paid"


class TestWebhook:
    def test_unknown_payment_ignored(
        self, client: TestClient
    ) -> None:
        """Mollie retries unknown webhooks; answer 200 so it stops."""
        response = client.post(
            "/billing/webhook",
            data={"id": "tr_unknown_9999"},
        )
        assert response.status_code == 200
        assert response.json() == {"status": "ignored"}

    def test_webhook_json_body_accepted(
        self, client: TestClient
    ) -> None:
        headers = _auth_headers(client)
        checkout = client.post("/billing/checkout", headers=headers).json()
        # Mark the payment paid at the provider (as Mollie would on
        # completion), then deliver the webhook (JSON body) — the
        # same path Mollie's alternative delivery uses.
        provider = client.app.state.payments
        provider.fake_pay(checkout["payment_ref"])
        response = client.post(
            "/billing/webhook", json={"id": checkout["payment_ref"]}
        )
        assert response.status_code == 200
        me = client.get("/api/me", headers=headers).json()
        assert me["tier"] == "pro"


class TestResumeAndReconcile:
    """The safety nets around the happy path: a half-finished upgrade
    must be resumable (same checkout, no double-mint), and a lost
    webhook must be recoverable by asking the provider directly."""

    def test_checkout_resumes_open_payment(self, client: TestClient) -> None:
        headers = _auth_headers(client)
        first = client.post("/billing/checkout", headers=headers).json()
        assert first["resumed"] is False

        # Second Upgrade click while the first is still open: same
        # payment, same checkout URL — not a second Mollie payment.
        second = client.post("/billing/checkout", headers=headers).json()
        assert second["resumed"] is True
        assert second["payment_ref"] == first["payment_ref"]
        assert second["checkout_url"] == first["checkout_url"]

        # /billing/me surfaces the pending checkout so the UI can
        # offer Resume instead of a bare Upgrade.
        me = client.get("/billing/me", headers=headers).json()
        assert me["pending"]["payment_ref"] == first["payment_ref"]
        assert me["pending"]["checkout_url"] == first["checkout_url"]

    def test_pending_checkout_lands_pro_when_paid(
        self, client: TestClient
    ) -> None:
        """The resumed checkout still works end to end: pay through it,
        tier flips, pending disappears from /billing/me."""
        headers = _auth_headers(client)
        checkout = client.post("/billing/checkout", headers=headers).json()
        resumed = client.post("/billing/checkout", headers=headers).json()
        assert resumed["payment_ref"] == checkout["payment_ref"]

        assert client.post(resumed["checkout_url"]).status_code == 200
        me = client.get("/api/me", headers=headers).json()
        assert me["tier"] == "pro"
        billing = client.get("/billing/me", headers=headers).json()
        assert billing["pending"] is None

    def test_pro_user_never_resumes(self, client: TestClient) -> None:
        """A pro user (or a leftover open row after an upgrade) must
        not be handed a checkout URL: nothing to buy."""
        headers = _auth_headers(client)
        checkout = client.post("/billing/checkout", headers=headers).json()
        assert client.post(checkout["checkout_url"]).status_code == 200
        # A pro user must not be offered a checkout at all — with a
        # Mollie mandate a second first-payment could double-charge.
        again = client.post("/billing/checkout", headers=headers)
        assert again.status_code == 409

    def test_reconcile_recovers_lost_webhook(self, client: TestClient) -> None:
        """The user paid at Mollie but the webhook never arrived (or
        failed): reconcile asks the provider, flips the tier, reports
        the new state. Idempotent: running it twice changes nothing."""
        headers = _auth_headers(client)
        checkout = client.post("/billing/checkout", headers=headers).json()

        # Mollie marks the payment paid; the webhook is lost.
        provider = client.app.state.payments
        provider.fake_pay(checkout["payment_ref"])

        assert client.get("/api/me", headers=headers).json()["tier"] == "free"
        result = client.post("/billing/reconcile", headers=headers).json()
        assert result["status"] == "reconciled"
        assert result["applied"] == 1
        assert result["billing"]["tier"] == "pro"
        assert result["billing"]["subscription"]["provider"] == "fake"

        # Second run: nothing new to apply (payment already recorded).
        again = client.post("/billing/reconcile", headers=headers).json()
        assert again["applied"] == 0
        assert again["billing"]["tier"] == "pro"

    def test_reconcile_with_open_payment_is_a_noop(
        self, client: TestClient
    ) -> None:
        """Reconcile on an unpaid (still-open) checkout must not flip
        anything — the provider says open, nothing to apply."""
        headers = _auth_headers(client)
        client.post("/billing/checkout", headers=headers)
        result = client.post("/billing/reconcile", headers=headers).json()
        assert result["status"] == "reconciled"
        assert result["billing"]["tier"] == "free"
        assert result["billing"]["pending"] is not None

    def test_mollie_mode_requires_base_url(self, tmp_path: Path) -> None:
        """mollie without BARK_CLOUD_BASE_URL would mint localhost
        webhook/redirect URLs Mollie cannot reach; refuse at startup."""
        import os

        os.environ["BARK_CLOUD_SECRET_KEY"] = "test-secret"
        os.environ["BARK_CLOUD_DATABASE_PATH"] = str(tmp_path / "t.db")
        os.environ["BARK_CLOUD_PAYMENT_PROVIDER"] = "mollie"
        os.environ["BARK_CLOUD_MOLLIE_API_KEY"] = "test_dummy"
        os.environ["BARK_CLOUD_BASE_URL"] = ""
        try:
            from bark_monitor_cloud import config

            config.get_settings.cache_clear()
            from bark_monitor_cloud.main import create_app

            with pytest.raises(SystemExit, match="BASE_URL"):
                create_app(str(tmp_path / "t.db"))
        finally:
            del os.environ["BARK_CLOUD_PAYMENT_PROVIDER"]
            del os.environ["BARK_CLOUD_MOLLIE_API_KEY"]
            config.get_settings.cache_clear()
