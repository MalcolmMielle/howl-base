"""Billing: upgrade to pro through the configured PaymentProvider.

Endpoints (all under /billing):

- ``GET /billing/me`` — tier, limits, active subscription summary.
- ``POST /billing/checkout`` — start a subscription checkout; returns
  the provider's checkout URL. The browser goes there, pays, comes
  back to the dashboard, and the webhook (below) flips the tier. An
  already-open checkout is resumed instead of re-minted.
- ``POST /billing/webhook`` — provider-to-app notification. Mollie
  POSTs ``id=<payment_ref>`` form-encoded; the provider interprets it.
  A paid first payment creates the recurring subscription at the
  provider and flips the user to pro.
- ``POST /billing/cancel`` — cancel at the provider and drop back to
  free (no proration in this build; the limits simply re-apply).
- ``POST /billing/fake/pay/{ref}`` — fake-provider only: the local
  "checkout page". Flips the fake payment to paid and runs the exact
  same event handling as the webhook, so tests and dev exercise the
  real upgrade path with no network.

Tier flips happen ONLY here (and in tests): users.tier is written by
billing events, never by the user.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from bark_monitor_cloud import tiers
from bark_monitor_cloud.config import get_settings
from bark_monitor_cloud.db import iso, utcnow
from bark_monitor_cloud.deps import get_current_user, get_db
from bark_monitor_cloud.payments import FakeProvider, PaymentError

router = APIRouter(prefix="/billing", tags=["billing"])


def get_provider(request: Request) -> Any:
    """The configured provider lives on app.state (created in create_app)."""
    return request.app.state.payments


def _record_payment(
    connection: Any,
    user_id: int,
    provider: str,
    ref: str,
    status: str,
    amount: str,
    currency: str,
    checkout_url: str | None = None,
) -> None:
    connection.execute(
        "INSERT INTO payments (user_id, provider, provider_ref,"
        " amount, currency, status, paid_at, created_at, checkout_url)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (provider_ref) DO UPDATE SET"
        " status = excluded.status, paid_at = excluded.paid_at",
        (
            user_id,
            provider,
            ref,
            amount,
            currency,
            status,
            iso(utcnow()) if status == "paid" else None,
            iso(utcnow()),
            checkout_url,
        ),
    )

def _activate(
    connection: Any,
    user_id: int,
    provider_name: str,
    provider: Any,
    customer_id: str | None,
    amount: str,
    currency: str,
) -> None:
    """Flip a user to pro: subscription at provider + tier update."""
    settings = get_settings()
    base = settings.base_url.rstrip("/")
    webhook_url = f"{base}/billing/webhook" if base else "/billing/webhook"
    sub = provider.create_subscription(
        customer_id or "",
        amount,
        currency,
        "1 month",
        f"bark monitor pro ({settings.pro_price} {settings.pro_currency}/month)",
        webhook_url,
    )
    now = utcnow()
    connection.execute(
        "INSERT INTO subscriptions (user_id, provider, provider_ref, status,"
        " tier, current_period_start, current_period_end, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            provider_name,
            sub["subscription_ref"],
            "active",
            tiers.TIER_PRO,
            iso(now),
            iso(now + timedelta(days=30)),
            iso(now),
        ),
    )
    connection.execute(
        "UPDATE users SET tier = ? WHERE id = ?", (tiers.TIER_PRO, user_id)
    )
    if customer_id:
        connection.execute(
            "UPDATE users SET mollie_customer_id = ? WHERE id = ?",
            (customer_id, user_id),
        )
    connection.commit()


def _deactivate(connection: Any, user_id: int, provider: Any) -> None:
    """Drop back to free: cancel at provider, mark rows, flip tier."""
    rows = connection.execute(
        "SELECT * FROM subscriptions WHERE user_id = ? AND status = 'active'",
        (user_id,),
    ).fetchall()
    customer_id = None
    user_row = connection.execute(
        "SELECT mollie_customer_id FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if user_row is not None:
        customer_id = user_row["mollie_customer_id"]
    for row in rows:
        if not customer_id:
            # Subscriptions are customer-scoped at Mollie; without the
            # customer id we cannot cancel there. Surface it loudly: a
            # silent pass would keep charging the user.
            raise PaymentError("cancel: missing mollie customer id")
        try:
            provider.cancel_subscription(customer_id, row["provider_ref"])
        except PaymentError:
            pass  # already canceled at the provider; mirror locally anyway
        connection.execute(
            "UPDATE subscriptions SET status = 'canceled' WHERE id = ?",
            (row["id"],),
        )
    connection.execute(
        "UPDATE users SET tier = ? WHERE id = ?", (tiers.TIER_FREE, user_id)
    )
    connection.commit()


def _pending_payment(connection: Any, user_id: int) -> Any:
    """The user's newest open payment, if any (a half-finished upgrade).

    Mollie checkout links live ~1h, so resuming beats re-minting: the
    user lands back on the same hosted page with their details
    prefilled, and the webhook's provider_ref still matches our row.
    """
    return connection.execute(
        "SELECT * FROM payments WHERE user_id = ? AND status = 'open'"
        " ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()


def _billing_state(
    connection: Any, user: dict[str, Any]
) -> dict[str, Any]:
    """Everything the Billing card needs: tier, limits, price,
    subscription, and any pending checkout to resume."""
    limits = tiers.user_limits(connection, user)
    sub = connection.execute(
        "SELECT provider, provider_ref, status, current_period_end"
        " FROM subscriptions WHERE user_id = ? AND status = 'active'"
        " ORDER BY id DESC LIMIT 1",
        (user["id"],),
    ).fetchone()
    settings = get_settings()
    pending: dict[str, Any] | None = None
    open_row = _pending_payment(connection, user["id"])
    if open_row is not None:
        pending = {
            "payment_ref": open_row["provider_ref"],
            "checkout_url": open_row["checkout_url"],
            "amount": open_row["amount"],
            "currency": open_row["currency"],
        }
    return {
        "tier": limits.tier,
        "max_devices": limits.max_devices,
        "history_days": limits.history_days,
        "pdfs_per_month": limits.pdfs_per_month,
        "price": {
            "amount": settings.pro_price,
            "currency": settings.pro_currency,
        },
        "subscription": dict(sub) if sub else None,
        "pending": pending,
    }


def _refreshed_billing_state(
    connection: Any, user: dict[str, Any]
) -> dict[str, Any]:
    """Billing state from a FRESH user row.

    ``user`` dicts are request-scoped snapshots; after reconcile applies
    provider events the tier on the snapshot is stale. Re-read before
    reporting, or the caller would be told they are still free right
    after being upgraded.
    """
    fresh = connection.execute(
        "SELECT * FROM users WHERE id = ?", (user["id"],)
    ).fetchone()
    return _billing_state(connection, dict(fresh))


def _apply_payment_event(
    connection: Any, provider: Any, event: dict[str, Any]
) -> Any:
    """Apply one normalized provider event to the local database.

    Returns the payments row this event belongs to, or None when the
    payment is unknown (webhook acknowledges and ignores).
    """
    if event["type"] != "payment.paid":
        return connection.execute(
            "SELECT * FROM payments WHERE provider_ref = ?",
            (event["payment_ref"],),
        ).fetchone()

    row = connection.execute(
        "SELECT * FROM payments WHERE provider_ref = ?",
        (event["payment_ref"],),
    ).fetchone()
    if row is None:
        return None

    settings = get_settings()
    _record_payment(
        connection,
        row["user_id"],
        provider.name,
        event["payment_ref"],
        "paid",
        event.get("amount", settings.pro_price),
        event.get("currency", settings.pro_currency),
    )
    active = connection.execute(
        "SELECT 1 FROM subscriptions WHERE user_id = ? AND status = 'active'",
        (row["user_id"],),
    ).fetchone()
    if active is None:
        user = connection.execute(
            "SELECT * FROM users WHERE id = ?", (row["user_id"],)
        ).fetchone()
        _activate(
            connection,
            user["id"],
            provider.name,
            provider,
            user["mollie_customer_id"],
            event.get("amount", settings.pro_price),
            event.get("currency", settings.pro_currency),
        )
    else:
        connection.commit()
    return row


@router.get("/me")
def billing_me(
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
) -> dict[str, Any]:
    """Tier + limits + subscription + pending checkout, for the UI."""
    return _billing_state(connection, user)


@router.post("/checkout")
def checkout(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
    provider=Depends(get_provider),
) -> dict[str, Any]:
    settings = get_settings()
    base = settings.base_url.rstrip("/") or str(request.base_url).rstrip("/")
    # A pro user has nothing to buy: refuse rather than mint a second
    # first-payment (which with a mandate could double-charge).
    active_sub = connection.execute(
        "SELECT 1 FROM subscriptions WHERE user_id = ? AND status = 'active'",
        (user["id"],),
    ).fetchone()
    if active_sub is not None:
        raise HTTPException(status_code=409, detail="already pro")
    # Resume before re-minting: an open payment means the user already
    # began an upgrade (Mollie checkout pages live ~1h). Re-creating
    # would orphan that payment and could double-charge a mandate.
    pending = _pending_payment(connection, user["id"])
    if pending is not None and pending["checkout_url"]:
        return {
            "checkout_url": pending["checkout_url"],
            "payment_ref": pending["provider_ref"],
            "amount": pending["amount"],
            "currency": pending["currency"],
            "resumed": True,
    }
    try:
        result = provider.start_checkout(
            email=user["email"],
            amount=settings.pro_price,
            currency=settings.pro_currency,
            description="bark monitor pro subscription",
            redirect_url=f"{base}/#/billing",
            webhook_url=f"{base}/billing/webhook",
            customer_id=user.get("mollie_customer_id"),
        )
    except PaymentError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    _record_payment(
        connection,
        user["id"],
        provider.name,
        result["payment_ref"],
        "open",
        settings.pro_price,
        settings.pro_currency,
        result["checkout_url"],
    )
    connection.execute(
        "UPDATE users SET mollie_customer_id = ? WHERE id = ?",
        (result["customer_id"], user["id"]),
    )
    connection.commit()
    return {
        "checkout_url": result["checkout_url"],
        "payment_ref": result["payment_ref"],
        "amount": settings.pro_price,
        "currency": settings.pro_currency,
        "resumed": False,
    }


@router.post("/webhook")
async def webhook(
    request: Request,
    connection=Depends(get_db),
    provider=Depends(get_provider),
) -> dict[str, str]:
    """Provider notification. Mollie sends form-encoded ``id=<ref>``."""
    content_type = request.headers.get("content-type", "")
    if "json" in content_type:
        payload = await request.json()
    else:
        form = await request.form()
        payload = dict(form)
    try:
        event = provider.handle_webhook(payload)
    except PaymentError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    if _apply_payment_event(connection, provider, event) is None:
        # Webhook for a payment we never started: acknowledge and
        # ignore (retrying would not help; Mollie would 500-mark us).
        return {"status": "ignored"}
    return {"status": "ok"}


@router.post("/reconcile")
def reconcile(
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
    provider=Depends(get_provider),
) -> dict[str, Any]:
    """Ask the provider what really happened to this user's payments.

    The safety net for webhook delivery trouble: the user returns from
    Mollie, the tier did not flip, and /billing/me still says free.
    Re-checking the provider and applying what we find fixes the tier
    without support intervention. Idempotent: a second run is a no-op.
    """
    rows = connection.execute(
        "SELECT * FROM payments WHERE user_id = ? ORDER BY id DESC",
        (user["id"],),
    ).fetchall()
    applied = 0
    errors: list[str] = []
    for row in rows:
        before = row["status"]
        try:
            event = provider.handle_webhook({"id": row["provider_ref"]})
        except PaymentError as error:
            errors.append(f"{row['provider_ref']}: {error}")
            continue
        if _apply_payment_event(connection, provider, event) is None:
            continue
        after = connection.execute(
            "SELECT status FROM payments WHERE provider_ref = ?",
            (row["provider_ref"],),
        ).fetchone()
        # Count only real state changes: a re-run over an already-
        # recorded payment is the idempotent no-op, not a new change.
        if after is not None and after["status"] != before:
            applied += 1
    return {
        "status": "reconciled",
        "checked": len(rows),
        "applied": applied,
        "billing": _refreshed_billing_state(connection, user),
        "errors": errors,
    }

@router.post("/cancel")
def cancel(
    user: dict[str, Any] = Depends(get_current_user),
    connection=Depends(get_db),
    provider=Depends(get_provider),
) -> dict[str, str]:
    _deactivate(connection, user["id"], provider)
    return {"status": "canceled", "tier": tiers.TIER_FREE}


@router.get("/fake/pay/{payment_ref}")
def fake_checkout_page(
    payment_ref: str,
    provider=Depends(get_provider),
) -> Response:
    """The simulated checkout page (fake provider only).

    The browser lands here from the Upgrade button with a GET;
    without this route the SPA catch-all would serve index.html and
    the click would look like "just a refresh". The Pay button POSTs
    to this same URL (the real payment flow) and redirects back.
    """
    if not isinstance(provider, FakeProvider):
        raise HTTPException(status_code=404, detail="fake provider not active")
    try:
        info = provider.payment_status(payment_ref)
    except PaymentError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return Response(
        _fake_checkout_html(
            ref=payment_ref,
            amount=info["amount"],
            currency=info["currency"],
        ),
        media_type="text/html",
    )


@router.post("/fake/pay/{payment_ref}")
def fake_pay(
    payment_ref: str,
    connection=Depends(get_db),
    provider=Depends(get_provider),
) -> RedirectResponse:
    """Fake provider only: the local checkout page's Pay button.
    Flips the fake payment to paid and runs the same event handling as
    the webhook."""
    if not isinstance(provider, FakeProvider):
        raise HTTPException(status_code=404, detail="fake provider not active")
    try:
        provider.fake_pay(payment_ref)
    except PaymentError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    if _apply_payment_event(
        connection, provider, provider.handle_webhook({"id": payment_ref})
    ) is None:
        raise HTTPException(status_code=404, detail="unknown payment")
    return RedirectResponse(url="/#/billing", status_code=303)


def _fake_checkout_html(ref: str, amount: str, currency: str) -> str:
    """A tiny self-contained checkout page, styled like the dashboard."""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>bark monitor — simulated checkout</title>
<style>
  :root {{ color-scheme: light; }}
  body {{
    font: 16px/1.5 system-ui, sans-serif; margin: 0; display: grid;
    place-items: center; min-height: 100vh;
    background: #f6f8fa; color: #1f2430;
  }}
  .sheet {{
    background: #fff; border: 1px solid #d0d7de; border-radius: 12px;
    padding: 2rem 2.5rem; max-width: 22rem; width: 90%;
    box-shadow: 0 8px 24px rgba(31, 36, 48, 0.08);
  }}
  h1 {{ font-size: 1.25rem; margin: 0 0 0.25rem; }}
  .tag {{ color: #57606a; font-size: 0.85rem; margin: 0 0 1.25rem; }}
  dl {{ margin: 0 0 1.5rem; }}
  dt {{ font-weight: 600; }}
  dd {{ margin: 0 0 0.75rem 0; color: #57606a; }}
  .pay {{
    display: block; width: 100%; padding: 0.65rem 1rem; font: inherit;
    background: #2da44e; color: #fff; border: 0; border-radius: 8px;
    cursor: pointer;
  }}
  .pay:hover {{ background: #2c974b; }}
  .fine {{ color: #8b949e; font-size: 0.8rem; text-align: center; margin-top: 1rem; }}
</style>
</head>
<body>
  <form class="sheet" method="post" action="/billing/fake/pay/{ref}">
    <h1>bark monitor pro</h1>
    <p class="tag">Simulated checkout — no money moves.</p>
    <dl>
      <dt>Plan</dt><dd>pro (10 devices · 90-day history · 40 PDFs/month)</dd>
      <dt>Amount</dt><dd id="amount">{amount} {currency}/month</dd>
      <dt>Payment ref</dt><dd><code>{ref}</code></dd>
    </dl>
    <button class="pay" type="submit">Pay {amount} {currency}</button>
    <p class="fine">You'll be returned to the dashboard.</p>
  </form>
</body>
</html>"""
