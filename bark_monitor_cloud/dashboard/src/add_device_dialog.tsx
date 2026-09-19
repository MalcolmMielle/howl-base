import { useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { createDevice, type DeviceOut } from "./api";

interface AddDeviceDialogProps {
  onClose: () => void;
  onCreated: (device: DeviceOut) => void;
}

// The add-device modal, shared by the Devices view and the onboarding
// checklist (step 1) so both create devices exactly the same way.
export function AddDeviceDialog({
  onClose,
  onCreated,
}: AddDeviceDialogProps): ReactNode {
  const [name, setName] = useState("");
  const [location, setLocation] = useState("");
  const [recordAudio, setRecordAudio] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // Escape closes the popup.
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const submit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const device = await createDevice(name, recordAudio, location);
      onCreated(device);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create device");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div
        className="modal card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="new-device-title"
        onClick={(event) => event.stopPropagation()}
      >
        <h2 id="new-device-title">Add device</h2>
        <p>
          A device is one bark monitor — your laptop or a Raspberry Pi.
        </p>
        <form onSubmit={submit}>
          <label htmlFor="device-name">Name</label>
          <input
            id="device-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Kitchen laptop, Living room Pi…"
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
              onClick={onClose}
            >
              Cancel
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
