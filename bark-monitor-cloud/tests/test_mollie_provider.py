"""MollieProvider tests on the real SDK, no network.

The SDK client accepts an injected httpx.Client, so a MockTransport
routes every call. These tests pin the URL topology — the exact
endpoints the old hand-rolled client got wrong (subscriptions are
customer-scoped: /v2/customers/{id}/subscriptions/...) — plus the
webhook normalization, the 404-unknown-payment ack path, and the
error mapping to PaymentError.

Mollie's API returns application/hal+json; the SDK matches on it, so
every mock response sets that content type (a plain application/json
mock is "unexpected response" per the SDK).
"""

from __future__ import annotations

import httpx
import pytest

from bark_monitor_cloud.payments import MollieProvider, PaymentError

CT = {"Content-Type": "application/hal+json"}


def _url(href: str = "https://x.test", type_: str = "application/json") -> dict:
    return {"href": href, "type": type_}


def _customer_body(cid: str = "cst_9") -> dict:
    return {
        "resource": "customer",
        "id": cid,
        "mode": "test",
        "name": "a@b.c",
        "email": "a@b.c",
        "locale": None,
        "metadata": None,
        "createdAt": "2026-01-01T00:00:00+00:00",
        "_links": {
            "self": _url(),
            "dashboard": _url(),
            "documentation": _url(),
        },
    }


def _payment_body(
    pid: str = "tr_X",
    status: str = "paid",
    subscription_id: str | None = None,
) -> dict:
    return {
        "resource": "payment",
        "id": pid,
        "mode": "test",
        "description": "bark monitor pro subscription",
        "amount": {"currency": "EUR", "value": "5.00"},
        "sequenceType": "first",
        "profileId": "pfl_1",
        "status": status,
        "createdAt": "2026-01-01T00:00:00+00:00",
        "paidAt": "2026-01-01T01:00:00+00:00",
        "_links": {
            "self": _url(),
            "dashboard": _url(),
            "checkout": _url("https://checkout.test", "text/html"),
        },
        "redirectUrl": "https://app/#/billing",
        "cancelUrl": None,
        "webhookUrl": "https://app/billing/webhook",
        "customerId": "cst_9",
        "mandateId": "mdt_1",
        "subscriptionId": subscription_id,
    }


def _subscription_body(
    sid: str = "sub_1", status: str = "active"
) -> dict:
    return {
        "resource": "subscription",
        "id": sid,
        "mode": "test",
        "status": status,
        "amount": {"currency": "EUR", "value": "5.00"},
        "times": None,
        "timesRemaining": None,
        "interval": "1 month",
        "startDate": "2026-01-01",
        "description": "bark monitor pro (5.00 EUR/month)",
        "method": None,
        "metadata": None,
        "webhookUrl": "https://app/billing/webhook",
        "customerId": "cst_9",
        "createdAt": "2026-01-01T00:00:00+00:00",
        "_links": {
            "self": _url(),
            "customer": _url(),
            "profile": _url(),
            "documentation": _url(),
        },
        "mandateId": None,
        "canceledAt": None,
        "nextPaymentDate": None,
        "applicationFee": None,
    }


class MollieMock:
    """Routes SDK calls, records method+path, serves canned payloads."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.responses: dict[
            tuple[str, str], httpx.Response | Exception
        ] = {
            ("POST", "/v2/customers"): httpx.Response(
                201, json=_customer_body(), headers=CT
            ),
            ("POST", "/v2/payments"): httpx.Response(
                201, json=_payment_body("tr_X", "open"), headers=CT
            ),
            ("GET", "/v2/payments/tr_X"): httpx.Response(
                200, json=_payment_body(), headers=CT
            ),
            (
                "POST",
                "/v2/customers/cst_9/subscriptions",
            ): httpx.Response(201, json=_subscription_body(), headers=CT),
            (
                "DELETE",
                "/v2/customers/cst_9/subscriptions/sub_1",
            ): httpx.Response(
                200, json=_subscription_body(status="canceled"), headers=CT
            ),
            (
                "GET",
                "/v2/customers/cst_9/subscriptions/sub_1",
            ): httpx.Response(200, json=_subscription_body(), headers=CT),
            ("GET", "/v2/payments/tr_missing"): httpx.Response(
                404,
                json={
                    "status": 404,
                    "title": "Not Found",
                    "detail": "No payment exists with token tr_missing.",
                    "_links": {"documentation": _url()},
                },
                headers=CT,
            ),
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        key = (request.method, request.url.path)
        if key not in self.responses:
            return httpx.Response(500, text="no route", headers=CT)
        value = self.responses[key]
        if isinstance(value, Exception):
            raise value
        return httpx.Response(
            value.status_code,
            json=value.json(),
            headers=CT,
            request=request,
        )


@pytest.fixture()
def mock() -> MollieMock:
    return MollieMock()


@pytest.fixture()
def provider(mock: MollieMock) -> MollieProvider:
    transport = httpx.MockTransport(mock.handler)
    client = httpx.Client(transport=transport)
    return MollieProvider(api_key="test_dummy", client=client)


class TestURLTopology:
    """The subscription endpoints must be customer-scoped."""

    def test_start_checkout_creates_customer_then_first_payment(
        self, provider: MollieProvider, mock: MollieMock
    ) -> None:
        result = provider.start_checkout(
            email="a@b.c",
            amount="5.00",
            currency="EUR",
            description="bark monitor pro subscription",
            redirect_url="https://app/#/billing",
            webhook_url="https://app/billing/webhook",
        )
        assert result == {
            "checkout_url": "https://checkout.test",
            "payment_ref": "tr_X",
            "customer_id": "cst_9",
        }
        assert mock.calls[0] == ("POST", "/v2/customers")
        assert mock.calls[1] == ("POST", "/v2/payments")

    def test_reuse_customer_skips_create(
        self, provider: MollieProvider, mock: MollieMock
    ) -> None:
        provider.start_checkout(
            email="a@b.c",
            amount="5.00",
            currency="EUR",
            description="d",
            redirect_url="https://app/#/billing",
            webhook_url="https://app/billing/webhook",
            customer_id="cst_9",
        )
        assert ("POST", "/v2/customers") not in mock.calls

    def test_create_subscription_is_customer_scoped(
        self, provider: MollieProvider, mock: MollieMock
    ) -> None:
        result = provider.create_subscription(
            customer_id="cst_9",
            amount="5.00",
            currency="EUR",
            interval="1 month",
            description="bark monitor pro",
            webhook_url="https://app/billing/webhook",
        )
        assert result == {"subscription_ref": "sub_1"}
        assert ("POST", "/v2/customers/cst_9/subscriptions") in mock.calls

    def test_cancel_is_customer_scoped(
        self, provider: MollieProvider, mock: MollieMock
    ) -> None:
        """The regression the SDK exists to prevent: cancel must hit
        /v2/customers/{id}/subscriptions/{ref}, never a top-level
        /v2/subscriptions/{ref} (which 404s and keeps billing)."""
        result = provider.cancel_subscription("cst_9", "sub_1")
        assert result == {"status": "canceled"}
        assert ("DELETE", "/v2/customers/cst_9/subscriptions/sub_1") in (
            mock.calls
        )
        assert ("DELETE", "/v2/subscriptions/sub_1") not in mock.calls

    def test_subscription_status_is_customer_scoped(
        self, provider: MollieProvider, mock: MollieMock
    ) -> None:
        result = provider.subscription_status("cst_9", "sub_1")
        assert result == {"status": "active"}
        assert (
            "GET",
            "/v2/customers/cst_9/subscriptions/sub_1",
        ) in mock.calls


class TestWebhook:
    def test_paid_event(self, provider: MollieProvider) -> None:
        event = provider.handle_webhook({"id": "tr_X"})
        assert event["type"] == "payment.paid"
        assert event["payment_ref"] == "tr_X"
        assert event["status"] == "paid"
        assert event["amount"] == "5.00"
        assert event["currency"] == "EUR"
        assert event["subscription_ref"] is None

    def test_subscription_link_carries_through(
        self, mock: MollieMock, provider: MollieProvider
    ) -> None:
        mock.responses[("GET", "/v2/payments/tr_X")] = httpx.Response(
            200,
            json=_payment_body(subscription_id="sub_9"),
            headers=CT,
        )
        event = provider.handle_webhook({"id": "tr_X"})
        assert event["subscription_ref"] == "sub_9"

    def test_missing_id_raises(
        self, provider: MollieProvider
    ) -> None:
        with pytest.raises(PaymentError, match="without payment id"):
            provider.handle_webhook({"id": ""})

    def test_unknown_payment_maps_to_payment_error(
        self, provider: MollieProvider
    ) -> None:
        """404 from Mollie -> PaymentError. The webhook route catches
        it and 400s; the router's unknown-payment ack case relies on
        _apply_payment_event finding no row, not on this being soft."""
        with pytest.raises(PaymentError, match="404"):
            provider.handle_webhook({"id": "tr_missing"})


class TestErrorMapping:
    def test_transport_error_maps_to_payment_error(
        self, mock: MollieMock
    ) -> None:
        mock.responses[("GET", "/v2/payments/tr_X")] = httpx.ConnectError(
            "boom"
        )
        transport = httpx.MockTransport(mock.handler)
        client = httpx.Client(transport=transport)
        provider = MollieProvider(api_key="test_dummy", client=client)
        with pytest.raises(PaymentError, match="mollie get payment"):
            provider.payment_status("tr_X")

    def test_api_500_maps_to_payment_error(
        self, mock: MollieMock, provider: MollieProvider
    ) -> None:
        mock.responses[("GET", "/v2/payments/tr_X")] = httpx.Response(
            500, text="kaboom", headers=CT
        )
        with pytest.raises(PaymentError, match="mollie get payment"):
            provider.payment_status("tr_X")

    def test_misconfigured_provider_raises(self) -> None:
        with pytest.raises(PaymentError, match="MOLLIE_API_KEY unset"):
            MollieProvider(api_key="")
