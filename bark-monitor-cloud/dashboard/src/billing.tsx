import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import {
  billingMe,
  cancelSubscription,
  startCheckout,
  type BillingMe,
} from "./api";

/** The plan card: upgrade CTA on free, subscription management on pro. */
export function BillingCard({ onChanged }: { onChanged?: () => void }): ReactNode {
  const [billing, setBilling] = useState<BillingMe | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = (): void => {
    billingMe()
      .then(setBilling)
      .catch(() => setBilling(null));
  };

  useEffect(refresh, []);

  if (billing === null) {
    return null; // loading or signed out
  }

  const upgrade = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      const { checkout_url } = await startCheckout();
      window.location.href = checkout_url;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Checkout failed");
    } finally {
      setBusy(false);
    }
  };

  const cancel = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await cancelSubscription();
      refresh();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cancel failed");
    } finally {
      setBusy(false);
    }
  };

  const price = `${billing.price.amount} ${billing.price.currency}/month`;

  if (billing.tier === "free") {
    return (
      <div className="card billing">
        <h3>Free plan</h3>
        <p className="fine">
          {billing.max_devices} device · {billing.history_days}-day history ·{" "}
          {billing.pdfs_per_month} PDFs/month.
        </p>
        <p>
          Upgrade to pro: 10 devices, 10-year history, 40 PDFs/month — {price}.
        </p>
        <button
          type="button"
          className="primary"
          onClick={upgrade}
          disabled={busy}
        >
          {busy ? "…" : `Upgrade to pro (${price})`}
        </button>
        {error !== null && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="card billing pro">
      <h3>Pro plan ✓</h3>
      <p className="fine">
        {billing.max_devices} devices · {billing.history_days}-day history ·{" "}
        {billing.pdfs_per_month} PDFs/month.
      </p>
      {billing.subscription !== null && (
        <p className="fine">
          Active until {new Date(billing.subscription.current_period_end).toLocaleDateString()}{" "}
          · {price}.
        </p>
      )}
      <button
        type="button"
        className="danger subtle"
        onClick={cancel}
        disabled={busy}
      >
        Cancel subscription (back to free)
      </button>
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

export function Billing({ onRefreshTier }: { onRefreshTier?: () => void }): ReactNode {
  return (
    <div className="view">
      <div className="view-head">
        <h2>Subscription</h2>
      </div>
      <BillingCard onChanged={onRefreshTier} />
    </div>
  );
}
