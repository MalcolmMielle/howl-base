import { useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import {
  billingMe,
  cancelSubscription,
  createDevice,
  deleteDevice,
  setAudioConsent,
  startCheckout,
  type BillingMe,
  type DeviceOut,
} from "./api";

interface DevicesProps {
  devices: DeviceOut[];
  onChanged: () => void;
  selectedIds: number[];
  onCreated: (id: number) => void;
}

/** The plan card: upgrade CTA on free, subscription management on pro. */
function BillingCard({ onChanged }: { onChanged: () => void }): ReactNode {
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
      onChanged();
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

export function Devices({
  devices,
  onChanged,
  selectedIds,
  onCreated,
}: DevicesProps): ReactNode {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<number | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [location, setLocation] = useState("");
  const [recordAudio, setRecordAudio] = useState(false);
  useEffect(() => {
    if (!showAdd) return;
    // Escape closes the popup.
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === "Escape") setShowAdd(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [showAdd]);


  const submit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const device = await createDevice(name, recordAudio, location);
      setShowAdd(false);
      onChanged();
      onCreated(device.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create device");
    } finally {
      setBusy(false);
    }
  };

  const toggleConsent = async (device: DeviceOut): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await setAudioConsent(device.id, !device.audio_consent);
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update consent");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: number): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await deleteDevice(id);
      setConfirmDelete(null);
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete device");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="view">
      <div className="view-head">
        <h2>Devices</h2>
        <button
          type="button"
          className="primary add-device-btn"
          onClick={() => setShowAdd(true)}
        >
          + Add device
        </button>
      </div>

      <BillingCard onChanged={onChanged} />

      {showAdd && (
        <div className="modal-overlay" onClick={() => setShowAdd(false)}>
          <div
            className="modal card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="new-device-title"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="new-device-title">Add device</h2>
            <form onSubmit={submit}>
              <label htmlFor="device-name">Name</label>
              <input
                id="device-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Living room Pi"
                required
                maxLength={64}
                autoFocus
              />

              <label htmlFor="device-location">Location</label>
              <input
                id="device-location"
                value={location}
                onChange={(e) => setLocation(e.target.value)}
                placeholder="Backyard, Nursery, Office…"
                maxLength={64}
              />

              <label className="switch">
                <input
                  type="checkbox"
                  checked={recordAudio}
                  onChange={(e) => setRecordAudio(e.target.checked)}
                />
                <span>Record audio</span>
              </label>
              <p className="fine">
                On means this device uploads audio recordings to the cloud.
                It can be changed later, per device.
              </p>

              {error !== null && (
                <p className="error" role="alert">
                  {error}
                </p>
              )}

              <div className="modal-actions">
                <button type="submit" disabled={busy || name.trim() === ""}>
                  {busy ? "…" : "Create device"}
                </button>
                <button
                  type="button"
                  className="subtle"
                  disabled={busy}
                  onClick={() => setShowAdd(false)}
                >
                  Cancel
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {devices.length === 0 ? (
        <div className="card">
          <h3>No devices yet</h3>
          <p>
            Create one, then pair it from the device with{" "}
            <code>bark-monitor-cloud-pair</code>.
          </p>
        </div>
      ) : (
        <ul className="device-list">
          {devices.map((device) => (
            <li
              key={device.id}
              className={
                selectedIds.includes(device.id)
                  ? "card device selected"
                  : "card device"
              }
            >
              <div className="device-head">
                <h3>{device.name}</h3>
                {device.pairing_code !== null && (
                  <span className="badge pairing">awaiting pairing</span>
                )}
              </div>

              {device.pairing_code !== null ? (
                <div className="pairing">
                  <p>
                    Pair this device by running, on the device:
                  </p>
                  <pre>
                    <code>
                      bark-monitor-cloud-pair \{"\n"}  --pairing-code{" "}
                      {device.pairing_code}
                    </code>
                  </pre>
                  <p className="fine">
                    The code works once and expires in 60 minutes.
                  </p>
                </div>
              ) : (
                <p className="fine ok">
                  Paired ✓ — mirroring events.
                  {selectedIds.includes(device.id) && " Included in the dashboard stats."}
                </p>
              )}

              <div className="consent">
                <label className="switch">
                  <input
                    type="checkbox"
                    checked={device.audio_consent}
                    onChange={() => toggleConsent(device)}
                    disabled={busy}
                    aria-label={`Audio upload consent for ${device.name}`}
                  />
                  <span>Upload audio recordings</span>
                </label>
                <p className="fine">
                  Off by default: audio stays on the device. Turning this on
                  lets the cloud store recordings for this device; turning it
                  off deletes all stored audio.
                </p>
              </div>

              {confirmDelete === device.id ? (
                <div className="confirm">
                  <p>
                    Delete <strong>{device.name}</strong> and all its mirrored
                    events? This cannot be undone.
                  </p>
                  <button
                    type="button"
                    className="danger"
                    onClick={() => remove(device.id)}
                    disabled={busy}
                  >
                    Yes, delete everything
                  </button>
                  <button type="button" onClick={() => setConfirmDelete(null)}>
                    Keep it
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  className="danger subtle"
                  onClick={() => setConfirmDelete(device.id)}
                >
                  Delete device…
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
