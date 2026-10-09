import { useState } from "react";
import type { ReactNode } from "react";
import {
  deleteDevice,
  newPairingCode,
  sendDeviceCommand,
  setAudioConsent,
  unpairDevice,
  type DeviceCommand,
  type DeviceOut,
} from "./api";
import { AddDeviceDialog } from "./add_device_dialog";
import { DevicePaths } from "./device_paths";
import { PairInstructions } from "./pairing";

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
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<number | null>(null);
  const [confirmUnpair, setConfirmUnpair] = useState<number | null>(null);
  // Per-device expand/collapse; unset defaults to expanded.
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [showAdd, setShowAdd] = useState(false);
  // The last command queued per device, shown as confirmation that
  // the click did something — delivery is async (the device applies
  // it on its next long-poll), so the UI cannot show the result yet.
  const [sent, setSent] = useState<Record<number, DeviceCommand>>({});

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

  const sendCommand = async (
    device: DeviceOut,
    command: DeviceCommand
  ): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await sendDeviceCommand(device.id, command);
      setSent((prev) => ({ ...prev, [device.id]: command }));
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not send the command"
      );
    } finally {
      setBusy(false);
    }
  };

  const regenCode = async (id: number): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await newPairingCode(id);
      onChanged();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not create pairing code"
      );
    } finally {
      setBusy(false);
    }
  };

  const unpair = async (id: number): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await unpairDevice(id);
      setConfirmUnpair(null);
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reset pairing");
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
        <AddDeviceDialog
          onClose={() => setShowAdd(false)}
          onCreated={(device) => {
            setShowAdd(false);
            onChanged();
            onCreated(device.id);
          }}
        />
      )}

      {devices.length === 0 ? (
        <div className="card">
          <h3>No devices yet</h3>
          <p>
            A device is one bark monitor — the laptop you already own, or
            a Raspberry Pi kit:
          </p>
          <DevicePaths />
          <p>
            Use <strong>+ Add device</strong> above, then pair it from
            the device with the pairing wizard
            (<code>bark-monitor-cloud-pair-gui</code>).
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
                <div className="device-head-row">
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
                  </button>
                  {device.pairing_code === null && (
                    <div className="recording-control">
                      {(() => {
                        // Fill = clickable, fade = not (the disabled
                        // state dims the fill). While the machine is
                        // recording, the Start button — the action
                        // that is running — gets the rotating dashed
                        // border. Lives in the header row so the
                        // controls work with the card collapsed.
                        const buttons: [DeviceCommand, string][] = [
                          ["start", "Start"],
                          ["pause", "Pause"],
                          ["unpause", "Resume"],
                          ["stop", "Stop"],
                        ];
                        return (
                          <div className="device-actions">
                            {buttons.map(([command, label]) => {
                              const running =
                                command === "start" &&
                                device.state === "recording";
                              return (
                                <button
                                  key={command}
                                  type="button"
                                  className={running ? "running" : ""}
                                  aria-pressed={running}
                                  onClick={() =>
                                    sendCommand(device, command)
                                  }
                                  disabled={
                                    busy ||
                                    device.state === "offline" ||
                                    (command === "start" &&
                                      device.state !== "stopped" &&
                                      device.state !== "unknown") ||
                                    (command === "pause" &&
                                      device.state === "paused") ||
                                    (command === "unpause" &&
                                      device.state !== "paused" &&
                                      device.state !== "unknown") ||
                                    (command === "stop" &&
                                      device.state === "stopped")
                                  }
                                >
                                  {running ? "Recording" : label}
                                </button>
                              );
                            })}
                          </div>
                        );
                      })()}
                    </div>
                  )}
                  <button
                    type="button"
                    className="device-head-toggle"
                    aria-expanded={open}
                    aria-controls={`device-body-${device.id}`}
                    aria-label={`${open ? "Collapse" : "Expand"} ${device.name}`}
                    onClick={() =>
                      setExpanded((prev) => ({ ...prev, [device.id]: !open }))
                    }
                  >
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
                </div>

                <div
                  className="device-body-wrap"
                  id={`device-body-${device.id}`}
                >
                  <div className="device-body">
                    {device.pairing_code !== null && (
                      <div className="pairing">
                        <PairInstructions code={device.pairing_code} />
                        <p>
                          To link the cloud Matrix bot (notifications and
                          control in your DM), send the bot:
                        </p>
                        <pre>
                          <code>!register {device.pairing_code}</code>
                        </pre>
                        <p className="fine">
                          The code works once and expires in 60 minutes.
                        </p>
                      </div>
                    )}

                    {device.pairing_code === null &&
                      (confirmUnpair === device.id ? (
                        <div className="confirm">
                          <p>
                            Reset the pairing of{" "}
                            <strong>{device.name}</strong>? Its recorder
                            stops syncing and starts the pairing wizard
                            again — pair it with the new code below, or
                            move it to a different account or server.
                          </p>
                          <button
                            type="button"
                            className="danger"
                            onClick={() => unpair(device.id)}
                            disabled={busy}
                          >
                            Yes, reset pairing
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmUnpair(null)}
                          >
                            Keep it
                          </button>
                        </div>
                      ) : (
                        <div className="device-actions">
                          <button
                            type="button"
                            className="subtle"
                            onClick={() => regenCode(device.id)}
                            disabled={busy}
                          >
                            New pairing code…
                          </button>
                          <button
                            type="button"
                            className="danger subtle"
                            onClick={() => setConfirmUnpair(device.id)}
                            disabled={busy}
                          >
                            Reset pairing…
                          </button>
                        </div>
                      ))}

                    {device.pairing_code === null && sent[device.id] !== undefined && (
                      <p className="ok">
                        {sent[device.id] === "unpause"
                          ? "Resume"
                          : sent[device.id]}{" "}
                        command queued — the header buttons update when
                        the device confirms.
                      </p>
                    )}
                    {device.pairing_code === null &&
                      device.state === "offline" && (
                        <p className="fine">
                          The device is not connected to the cloud right
                          now, so commands cannot reach it.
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
      {error !== null && (
        <p className="error" role="alert">{error}</p>
      )}
    </div>
  );
}
