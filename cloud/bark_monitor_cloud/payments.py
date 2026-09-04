"""Payment provider abstraction: Mollie behind a small interface.

The app never talks to Mollie directly — it talks to
`PaymentProvider`. Two implementations:

- `MollieProvider`: the real thing. Speaks the Mollie Payments API v2
  (REST + Bearer token) via httpx, no SDK. The subscription flow:
  a first ``sequenceType=first`` payment (which creates the customer
  mandate), then a subscription on that customer; the webhook reports
  later events. The provider itself is stateless — the cloud app
  persists the Mollie customer id on the user row.
- `FakeProvider`: no network, table-driven state machine. Tests, local
  dev and the "no billing configured" mode use it: checkout returns a
  local URL, and hitting ``/billing/fake/pay/<ref>`` flips the state
  to paid, so the whole upgrade journey is exercisable end to end.

The interface is deliberately tiny: checkout, subscribe, status,
cancel, webhook. Anything else (refunds, coupons, plan changes) stays
outside the cloud app until needed.
"""

from __future__ import annotations

import uuid
from typing import Any, Protocol

import httpx

from bark_monitor_cloud.config import get_settings

MOLLIE_API = "https://api.mollie.com/v2"


class PaymentError(Exception):
    """The provider refused or the provider call failed."""


class PaymentProvider(Protocol):
    """The billing seam. Everything tier-related goes through this."""

    name: str

    def start_checkout(
        self,
        email: str,
        amount: str,
        currency: str,
        description: str,
        redirect_url: str,
        webhook_url: str,
        customer_id: str | None = None,
    ) -> dict[str, Any]:
        """Start a subscription checkout (first payment + mandate).

        Returns ``checkout_url``, ``payment_ref`` and the provider
        ``customer_id`` (created on first checkout when ``customer_id``
        is None, reused afterwards). Raises PaymentError on failure.
        """

    def create_subscription(
        self,
        customer_id: str,
        amount: str,
        currency: str,
        interval: str,
        description: str,
        webhook_url: str,
    ) -> dict[str, Any]:
        """Create a recurring subscription on a paying customer."""

    def payment_status(self, payment_ref: str) -> dict[str, Any]:
        """Fetch one payment: at least ``status``/``amount``/``currency``."""

    def subscription_status(self, subscription_ref: str) -> dict[str, Any]:
        """Fetch one subscription: at least ``status``."""

    def cancel_subscription(self, subscription_ref: str) -> dict[str, Any]:
        """Cancel a subscription at the provider."""

    def handle_webhook(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Interpret a provider webhook POST.

        Returns a normalized event: ``{"type": …, "payment_ref": …,
        "status": …, "subscription_ref": …}`` where type is one of
        ``payment.paid | payment.canceled | subscription.canceled |
        payment.updated``. Raises PaymentError when the payload cannot
        be interpreted.
        """


# --------------------------------------------------------------------- #
# Mollie
# --------------------------------------------------------------------- #


class MollieProvider:
    """PaymentProvider over the Mollie Payments API v2.

    Credentials: ``BARK_CLOUD_MOLLIE_API_KEY`` (live_* or test_*).
    Every call goes through ``_request``, which maps transport and
    HTTP errors to PaymentError so a provider outage surfaces as a
    clean 502, never a stack trace.
    """

    name = "mollie"

    def __init__(self, api_key: str | None = None, timeout: float = 10.0) -> None:
        self._api_key = api_key or get_settings().mollie_api_key
        if not self._api_key:
            raise PaymentError("Mollie selected but BARK_CLOUD_MOLLIE_API_KEY unset")
        self._timeout = timeout

    def _request(
        self, method: str, path: str, json: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            response = httpx.request(
                method,
                MOLLIE_API + path,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json=json,
                timeout=self._timeout,
            )
        except httpx.HTTPError as error:
            raise PaymentError(f"mollie unreachable: {error}") from error
        if response.status_code >= 400:
            raise PaymentError(
                f"mollie {method} {path} -> {response.status_code}: "
                f"{response.text[:200]}"
            )
        return response.json()

    def start_checkout(
        self,
        email: str,
        amount: str,
        currency: str,
        description: str,
        redirect_url: str,
        webhook_url: str,
        customer_id: str | None = None,
    ) -> dict[str, Any]:
        if customer_id is None:
            body = self._request(
                "POST", "/customers", {"name": email, "email": email}
            )
            customer_id = body["id"]
        body = self._request(
            "POST",
            "/payments",
            {
                "amount": {"currency": currency, "value": amount},
                "description": description,
                "redirectUrl": redirect_url,
                "webhookUrl": webhook_url,
                "customerId": customer_id,
                "sequenceType": "first",
            },
        )
        return {
            "checkout_url": body["_links"]["checkout"]["href"],
            "payment_ref": body["id"],
            "customer_id": customer_id,
        }

    def create_subscription(
        self,
        customer_id: str,
        amount: str,
        currency: str,
        interval: str,
        description: str,
        webhook_url: str,
    ) -> dict[str, Any]:
        body = self._request(
            "POST",
            f"/customers/{customer_id}/subscriptions",
            {
                "amount": {"currency": currency, "value": amount},
                "interval": interval,
                "description": description,
                "webhookUrl": webhook_url,
            },
        )
        return {"subscription_ref": body["id"]}

    def payment_status(self, payment_ref: str) -> dict[str, Any]:
        body = self._request("GET", f"/payments/{payment_ref}")
        return {
            "status": body["status"],
            "amount": body["amount"]["value"],
            "currency": body["amount"]["currency"],
        }

    def subscription_status(self, subscription_ref: str) -> dict[str, Any]:
        body = self._request("GET", f"/subscriptions/{subscription_ref}")
        return {"status": body["status"]}

    def cancel_subscription(self, subscription_ref: str) -> dict[str, Any]:
        body = self._request("DELETE", f"/subscriptions/{subscription_ref}")
        return {"status": body.get("status", "canceled")}

    def handle_webhook(self, payload: dict[str, Any]) -> dict[str, Any]:
        payment_ref = str(payload.get("id", ""))
        if not payment_ref:
            raise PaymentError("mollie webhook without payment id")
        payment = self._request("GET", f"/payments/{payment_ref}")
        status = payment.get("status", "")
        event_type = "payment.updated"
        if status == "paid":
            event_type = "payment.paid"
        elif status in ("canceled", "expired", "failed"):
            event_type = "payment.canceled"
        subscription_ref: str | None = None
        subscription_link = payment.get("_links", {}).get("subscription")
        if isinstance(subscription_link, dict):
            subscription_ref = subscription_link.get("id")
        return {
            "type": event_type,
            "payment_ref": payment_ref,
            "status": status,
            "amount": payment["amount"]["value"],
            "currency": payment["amount"]["currency"],
            "subscription_ref": subscription_ref,
        }


# --------------------------------------------------------------------- #
# Fake
# --------------------------------------------------------------------- #


class FakeProvider:
    """In-memory PaymentProvider: deterministic, no network.

    State lives per-instance (the billing router keeps one on
    ``app.state``): payments dict payment_ref -> status, subscriptions
    dict subscription_ref -> status. ``start_checkout`` leaves the
    payment ``open``; ``fake_pay`` flips it — the fake "checkout page"
    route calls that. Webhook payloads are the same shape Mollie sends
    (``{"id": <payment_ref>}``).
    """

    name = "fake"

    def __init__(self, base_url: str = "") -> None:
        self._base_url = base_url.rstrip("/")
        self.payments: dict[str, str] = {}
        # Per-payment price, so the simulated checkout page shows the
        # operator's configured pro price, not a hardcoded one.
        self.payment_amounts: dict[str, tuple[str, str]] = {}
        self.subscriptions: dict[str, str] = {}
        self.customers: dict[str, str] = {}

    def set_base_url(self, base_url: str) -> None:
        self._base_url = base_url.rstrip("/")

    def start_checkout(
        self,
        email: str,
        amount: str,
        currency: str,
        description: str,
        redirect_url: str,
        webhook_url: str,
        customer_id: str | None = None,
    ) -> dict[str, Any]:
        if customer_id is None:
            customer_id = f"cst_fake_{uuid.uuid4().hex[:8]}"
            self.customers[customer_id] = email
        payment_ref = f"tr_fake_{uuid.uuid4().hex[:12]}"
        self.payments[payment_ref] = "open"
        self.payment_amounts[payment_ref] = (amount, currency)
        # The "checkout page": a local URL tests/dev hit to flip the
        # payment to paid. Derived from the redirect target when no
        # explicit base URL was configured (same app, same origin).
        base = self._base_url or redirect_url.split("/#")[0].rstrip("/")
        checkout = f"{base}/billing/fake/pay/{payment_ref}"
        return {
            "checkout_url": checkout,
            "payment_ref": payment_ref,
            "customer_id": customer_id,
        }

    def fake_pay(self, payment_ref: str) -> None:
        if payment_ref not in self.payments:
            raise PaymentError(f"unknown fake payment {payment_ref}")
        self.payments[payment_ref] = "paid"

    def create_subscription(
        self,
        customer_id: str,
        amount: str,
        currency: str,
        interval: str,
        description: str,
        webhook_url: str,
    ) -> dict[str, Any]:
        subscription_ref = f"sub_fake_{uuid.uuid4().hex[:12]}"
        self.subscriptions[subscription_ref] = "active"
        return {"subscription_ref": subscription_ref}

    def payment_status(self, payment_ref: str) -> dict[str, Any]:
        status = self.payments.get(payment_ref)
        if status is None:
            raise PaymentError(f"unknown fake payment {payment_ref}")
        amount, currency = self.payment_amounts.get(payment_ref, ("5.00", "EUR"))
        return {"status": status, "amount": amount, "currency": currency}

    def subscription_status(self, subscription_ref: str) -> dict[str, Any]:
        status = self.subscriptions.get(subscription_ref)
        if status is None:
            raise PaymentError(f"unknown fake subscription {subscription_ref}")
        return {"status": status}

    def cancel_subscription(self, subscription_ref: str) -> dict[str, Any]:
        if subscription_ref not in self.subscriptions:
            raise PaymentError(f"unknown fake subscription {subscription_ref}")
        self.subscriptions[subscription_ref] = "canceled"
        return {"status": "canceled"}

    def handle_webhook(self, payload: dict[str, Any]) -> dict[str, Any]:
        payment_ref = str(payload.get("id", ""))
        if payment_ref not in self.payments:
            # Unknown payment: normalize to an event the router can
            # acknowledge-and-ignore (a 200 to the provider, so it stops
            # retrying), like the Mollie provider's unfetchable case.
            return {
                "type": "payment.unknown",
                "payment_ref": payment_ref,
                "status": "unknown",
                "amount": "",
                "currency": "",
                "subscription_ref": None,
            }
        status = self.payments[payment_ref]
        amount, currency = self.payment_amounts.get(payment_ref, ("5.00", "EUR"))
        event_type = (
            "payment.paid" if status == "paid" else "payment.updated"
        )
        return {
            "type": event_type,
            "payment_ref": payment_ref,
            "status": status,
            "amount": amount,
            "currency": currency,
            "subscription_ref": None,
        }
