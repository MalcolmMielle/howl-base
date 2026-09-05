"""Payment provider abstraction: Mollie behind a small interface.

The app never talks to Mollie directly — it talks to
`PaymentProvider`. Two implementations:

- `MollieProvider`: the real thing, on Mollie's official Python SDK
  (`mollie-api-py`; Speakeasy-generated, httpx + pydantic). The
  subscription flow: a first ``sequenceType=first`` payment (which
  creates the customer mandate), then a subscription on that customer;
  the webhook reports later events. The provider itself is stateless —
  the cloud app persists the Mollie customer id on the user row.
  Customer-scoped subscription endpoints (cancel/get) are the SDK's
  job: it encodes the ``/customers/{id}/subscriptions`` URL topology
  so this file cannot get it wrong.
- `FakeProvider`: no network, table-driven state machine. Tests, local
  dev and the "no billing configured" mode use it: checkout returns a
  local URL, and hitting ``/billing/fake/pay/<ref>`` flips the state
  to paid, so the whole upgrade journey is exercisable end to end.

The interface is deliberately tiny: checkout, subscribe, status,
cancel, webhook. Anything else (refunds, coupons, plan changes) stays
outside the cloud app until needed.

All SDK errors (`APIError`, `ErrorResponse`, `NoResponseError`,
`ResponseValidationError`) map to `PaymentError` at this seam, so the
routers see one failure type — a provider outage surfaces as a clean
502, never a stack trace.
"""

from __future__ import annotations

import uuid
from typing import Any, Protocol

from mollie import ClientSDK
from mollie.models import (
    Amount,
    EntityCustomer,
    PaymentRequest,
    Security,
    SubscriptionRequest,
)
from mollie.models.sequence_type import SequenceType
from mollie.utils import RetryConfig

from bark_monitor_cloud.config import get_settings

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

    def subscription_status(
        self, customer_id: str, subscription_ref: str
    ) -> dict[str, Any]:
        """Fetch one subscription: at least ``status``.

        Customer-scoped: Mollie has no top-level subscription GET.
        """

    def cancel_subscription(
        self, customer_id: str, subscription_ref: str
    ) -> dict[str, Any]:
        """Cancel a subscription at the provider.

        Customer-scoped: Mollie cancels via
        ``/customers/{customerId}/subscriptions/{id}`` — a top-level
        DELETE would 404 and keep the customer billed.
        """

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
    """PaymentProvider on Mollie's official Python SDK (`mollie-api-py`).

    Credentials: ``BARK_CLOUD_MOLLIE_API_KEY`` (live_* or test_*).
    One ``ClientSDK`` per provider instance, configured fail-fast:
    no retries and a per-request timeout, so a Mollie outage surfaces
    as one clean PaymentError instead of long retry backoffs on a
    request thread. Every SDK exception type is mapped in ``_call``.
    """

    name = "mollie"

    def __init__(
        self,
        api_key: str | None = None,
        timeout_ms: int = 10_000,
        client: Any = None,
    ) -> None:
        key = api_key or get_settings().mollie_api_key
        if not key:
            raise PaymentError("Mollie selected but BARK_CLOUD_MOLLIE_API_KEY unset")
        self._sdk = ClientSDK(
            security=Security(api_key=key),
            # "none": a webhook/checkout thread must fail fast, not
            # spend seconds in SDK backoff retries on a 5xx.
            retry_config=RetryConfig(
                strategy="none", backoff=None, retry_connection_errors=False
            ),
            timeout_ms=timeout_ms,
            client=client,
        )

    @staticmethod
    def _describe(error: Exception) -> str:
        """One-line human summary of an SDK error for PaymentError."""
        data = getattr(error, "data", None)  # ErrorResponse
        if data is not None and getattr(data, "status", None):
            return f"mollie {data.status} {data.title}: {data.detail}"
        body = getattr(error, "body", None)
        if body:
            return f"mollie: {str(body)[:200]}"
        return f"mollie: {error}"

    @staticmethod
    def _enum_value(value: Any) -> str:
        """SDK statuses are str-mixin Enums; ``str()`` on those yields
        "PaymentResponseStatus.PAID", not "paid". Always take .value
        (falling back for plain strings)."""
        enum_value = getattr(value, "value", None)
        return enum_value if isinstance(enum_value, str) else str(value)

    def _call(self, operation: str, func: Any, *args: Any, **kwargs: Any) -> Any:
        """Run one SDK call, mapping every failure to PaymentError."""
        try:
            return func(*args, **kwargs)
        except PaymentError:
            raise
        except Exception as error:  # SDK errors: ClientError subclasses et al.
            raise PaymentError(f"{operation} failed: {self._describe(error)}") from (
                error
            )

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
            customer = self._call(
                "mollie create customer",
                self._sdk.customers.create,
                entity_customer=EntityCustomer(name=email, email=email),
            )
            customer_id = customer.id
        payment = self._call(
            "mollie create payment",
            self._sdk.payments.create,
            payment_request=PaymentRequest(
                description=description,
                amount=Amount(currency=currency, value=amount),
                redirect_url=redirect_url,
                webhook_url=webhook_url,
                customer_id=customer_id,
                sequence_type=SequenceType.FIRST,
            ),
        )
        checkout = payment.links.checkout
        if checkout is None:
            raise PaymentError("mollie payment without checkout link")
        return {
            "checkout_url": checkout.href,
            "payment_ref": payment.id,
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
        subscription = self._call(
            "mollie create subscription",
            self._sdk.subscriptions.create,
            customer_id=customer_id,
            subscription_request=SubscriptionRequest(
                amount=Amount(currency=currency, value=amount),
                interval=interval,
                description=description,
                webhook_url=webhook_url,
            ),
        )
        return {"subscription_ref": subscription.id}

    def payment_status(self, payment_ref: str) -> dict[str, Any]:
        payment = self._call(
            "mollie get payment", self._sdk.payments.get, payment_id=payment_ref
        )
        return {
            "status": self._enum_value(payment.status),
            "amount": payment.amount.value,
            "currency": payment.amount.currency,
        }

    def subscription_status(
        self, customer_id: str, subscription_ref: str
    ) -> dict[str, Any]:
        subscription = self._call(
            "mollie get subscription",
            self._sdk.subscriptions.get,
            customer_id=customer_id,
            subscription_id=subscription_ref,
        )
        return {"status": self._enum_value(subscription.status)}

    def cancel_subscription(
        self, customer_id: str, subscription_ref: str
    ) -> dict[str, Any]:
        subscription = self._call(
            "mollie cancel subscription",
            self._sdk.subscriptions.cancel,
            customer_id=customer_id,
            subscription_id=subscription_ref,
        )
        return {"status": self._enum_value(subscription.status)}

    def handle_webhook(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Mollie POSTs ``id=<payment_ref>``; fetch and normalize."""
        payment_ref = str(payload.get("id", ""))
        if not payment_ref:
            raise PaymentError("mollie webhook without payment id")
        payment = self._call(
            "mollie get payment", self._sdk.payments.get, payment_id=payment_ref
        )
        status = self._enum_value(payment.status)
        event_type = "payment.updated"
        if status == "paid":
            event_type = "payment.paid"
        elif status in ("canceled", "expired", "failed"):
            event_type = "payment.canceled"
        return {
            "type": event_type,
            "payment_ref": payment_ref,
            "status": status,
            "amount": payment.amount.value,
            "currency": payment.amount.currency,
            "subscription_ref": payment.subscription_id,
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

    def subscription_status(
        self, customer_id: str, subscription_ref: str
    ) -> dict[str, Any]:
        status = self.subscriptions.get(subscription_ref)
        if status is None:
            raise PaymentError(f"unknown fake subscription {subscription_ref}")
        return {"status": status}

    def cancel_subscription(
        self, customer_id: str, subscription_ref: str
    ) -> dict[str, Any]:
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
