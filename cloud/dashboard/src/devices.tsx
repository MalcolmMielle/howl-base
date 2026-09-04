import { useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import {
  createDevice,
  deleteDevice,
  setAudioConsent,
  type DeviceOut,
} from "./api";

interface DevicesProps {
  devices: DeviceOut[];
  onChanged: () => void;
  selectedIds: number[];
  onCreated: (id: number) => void;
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
  // Per-device expand/collapse; unset defaults to expanded.
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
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
          {devices.map((device) => {
            const open = expanded[device.id] ?? true;
            const selected = selectedIds.includes(device.id);
            return (
              <li
                key={device.id}
                className={`card device${open ? " open" : ""}${
                  selected ? " selected" : ""
                }`}
              >
                <button
                  type="button"
                  className="device-head"
                  aria-expanded={open}
                  aria-controls={`device-body-${device.id}`}
                  onClick={() =>
                    setExpanded((prev) => ({ ...prev, [device.id]: !open }))
                  }
                >
                  <span className="device-heading">
                    <h3>{device.name}</h3>
                    <span className="device-sub">
                      <span
                        className={`dot ${
                          device.pairing_code === null ? "paired" : "pending"
                        }`}
                        aria-hidden="true"
                      />
                      {device.pairing_code === null
                        ? "Paired · mirroring events"
                        : "Waiting to pair"}
                    </span>
                  </span>
                  <span className="device-badges">
                    {selected && (
                      <span className="badge in-stats">in stats</span>
                    )}
                    {device.pairing_code !== null && (
                      <span className="badge pairing">awaiting pairing</span>
                    )}
                  </span>
                  <span className="chevron" aria-hidden="true">
                    <svg viewBox="0 0 16 16" width="14" height="14">
                      <path
                        d="M4 6l4 4 4-4"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  </span>
                </button>

                <div
                  className="device-body-wrap"
                  id={`device-body-${device.id}`}
                >
                  <div className="device-body">
                    {device.pairing_code !== null && (
                      <div className="pairing">
                        <p>Pair this device by running, on the device:</p>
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
                        Off by default: audio stays on the device. Turning this
                        on lets the cloud store recordings for this device;
                        turning it off deletes all stored audio.
                      </p>
                    </div>

                    {confirmDelete === device.id ? (
                      <div className="confirm">
                        <p>
                          Delete <strong>{device.name}</strong> and all its
                          mirrored events? This cannot be undone.
                        </p>
                        <button
                          type="button"
                          className="danger"
                          onClick={() => remove(device.id)}
                          disabled={busy}
                        >
                          Yes, delete everything
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmDelete(null)}
                        >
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
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
