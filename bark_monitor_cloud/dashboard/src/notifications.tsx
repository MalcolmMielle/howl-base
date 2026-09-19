import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import {
  matrixStatus,
  newPairingCode,
  unlinkMatrix,
  type DeviceOut,
  type MatrixStatus,
} from "./api";

interface NotificationsProps {
  devices: DeviceOut[];
  onDevicesChanged: () => void;
}

// The notification channels this dashboard can configure. Matrix is the
// first; the list is the seam where web push / email land later.
const CHANNELS = [
  { id: "matrix", label: "Matrix" },
] as const;

type ChannelId = (typeof CHANNELS)[number]["id"];

interface ChannelSettingsProps {
  status: MatrixStatus;
  onClose: () => void;
}

function MatrixSettingsDialog({ status, onClose }: ChannelSettingsProps): ReactNode {
  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div
        className="modal card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="channel-settings-title"
        onClick={(event) => event.stopPropagation()}
      >
        <h2 id="channel-settings-title">Matrix server status</h2>
        <dl className="settings-list">
          <dt>Bot account</dt>
          <dd>
            <code>{status.configured ? status.bot_user_id : "not set"}</code>
          </dd>
          <dt>Homeserver</dt>
          <dd>
            <code>{status.bot_homeserver !== "" ? status.bot_homeserver : "not set"}</code>
          </dd>
          <dt>Linked chat</dt>
          <dd>
            {status.linked ? (
              <code>{status.matrix_id}</code>
            ) : (
              "not linked"
            )}
          </dd>
          <dt>Last bark notification</dt>
          <dd>
            {status.last_notified_at !== null
              ? new Date(status.last_notified_at).toLocaleString()
              : "never"}
          </dd>
        </dl>
        <p className="fine">
          Server-side settings: coalesced summaries at most every 5
          minutes; recorder commands expire after 10 minutes.
        </p>
        <div className="modal-actions">
          <button type="button" className="subtle" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}

export function Notifications({
  devices,
  onDevicesChanged,
}: NotificationsProps): ReactNode {
  const [channel, setChannel] = useState<ChannelId>("matrix");
  const [status, setStatus] = useState<MatrixStatus | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const refreshStatus = (): void => {
    setLoadFailed(false);
    matrixStatus()
      .then((body: MatrixStatus): void => setStatus(body))
      .catch(() => setLoadFailed(true));
  };

  useEffect(refreshStatus, []);

  const pendingCode = devices.find((device) => device.pairing_code !== null);
  const registerCommand =
    pendingCode !== undefined && pendingCode.pairing_code !== null
      ? `!register ${pendingCode.pairing_code}`
      : null;

  const generateCode = async (id: number): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await newPairingCode(id);
      onDevicesChanged();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not create pairing code"
      );
    } finally {
      setBusy(false);
    }
  };

  const unlink = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      setStatus(await unlinkMatrix());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not unlink");
    } finally {
      setBusy(false);
    }
  };

  const copyRegister = async (): Promise<void> => {
    if (registerCommand === null) {
      return;
    }
    try {
      await navigator.clipboard.writeText(registerCommand);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard access denied: the command stays selectable.
    }
  };

  const renderMatrixPanel = (): ReactNode => {
    if (status === null) {
      return <p className="fine">Loading…</p>;
    }
    if (!status.configured) {
      return (
        <p className="fine">
          This server runs without the Matrix bot. Contact the operator,
          or use the device-side bot from the{" "}
          <a href="https://malcolmmielle.codeberg.page/bark_monitor/@pages/matrix_bot/">
            documentation
          </a>
          .
        </p>
      );
    }
    if (status.linked) {
      return (
        <>
          <p>
            Linked to <code>{status.matrix_id}</code> — bark
            notifications and recorder control arrive in that chat.
          </p>
          <p className="fine">
            Commands: <code>!stop</code>, <code>!start</code>,{" "}
            <code>!pause</code>, <code>!unpause</code>,{" "}
            <code>!status</code> — each takes an optional device name.
          </p>
          <button
            type="button"
            className="danger subtle"
            onClick={unlink}
            disabled={busy}
          >
            Unlink this chat
          </button>
        </>
      );
    }
    return (
      <>
        <p>
          <strong>1.</strong> Open a direct chat with the bot:{" "}
          <a
            href={`https://matrix.to/#/${status.bot_user_id}`}
            target="_blank"
            rel="noreferrer"
          >
            {status.bot_user_id}
          </a>
        </p>
        {devices.length === 0 ? (
          <p>
            <strong>2.</strong> Add a device first ({" "}
            <a href="#/devices">Devices</a> ) — registration uses its
            pairing code.
          </p>
        ) : registerCommand !== null ? (
          <>
            <p>
              <strong>2.</strong> Send this to the bot in your new chat:
            </p>
            <pre>
              <code>{registerCommand}</code>
            </pre>
            <button type="button" className="subtle" onClick={copyRegister}>
              {copied ? "Copied" : "Copy command"}
            </button>
            <p className="fine">
              The code links your account but is not consumed: your
              device can still pair with it.
            </p>
          </>
        ) : (
          <>
            <p>
              <strong>2.</strong> Generate a pairing code for one of your
              devices, then send it to the bot:
            </p>
            {devices.map((device) => (
              <button
                key={device.id}
                type="button"
                className="subtle"
                onClick={() => generateCode(device.id)}
                disabled={busy}
              >
                Code for {device.name}
              </button>
            ))}
            <p className="fine">
              The code also works for pairing the device itself, and
              expires in 60 minutes.
            </p>
          </>
        )}
      </>
    );
  };

  if (loadFailed) {
    return (
      <div className="view">
        <div className="view-head">
          <h2>Notifications</h2>
        </div>
        <div className="card">
          <h3>Could not load the notification settings</h3>
          <p className="fine">
            The server did not answer. If the Notifications tab is new on
            this server, restart the API process so the new endpoint is
            served.
          </p>
          <button type="button" className="subtle" onClick={refreshStatus}>
            Retry
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="view">
      <div className="view-head">
        <h2>Notifications</h2>
      </div>

      <div className="card notifications">
        <div
          className="channel-list"
          role="radiogroup"
          aria-label="Notification channel"
        >
          {CHANNELS.map((entry) => (
            <button
              key={entry.id}
              type="button"
              role="radio"
              aria-checked={channel === entry.id}
              className={
                channel === entry.id
                  ? "channel-card selected"
                  : "channel-card"
              }
              onClick={() => setChannel(entry.id)}
            >
              <span className="channel-name">{entry.label}</span>
              <span
                className={
                  status !== null && status.configured && status.linked
                    ? "channel-state connected"
                    : "channel-state"
                }
              >
                {status === null
                  ? "Loading…"
                  : !status.configured
                    ? "Not available"
                    : status.linked
                      ? "Connected"
                      : "Not connected"}
              </span>
            </button>
          ))}
        </div>
        <p className="fine">
          More channels (web push, email) will appear here.
        </p>
        {renderMatrixPanel()}
      </div>

      <button
        type="button"
        className="subtle"
        onClick={() => setShowSettings(true)}
      >
        Channel settings…
      </button>
      {showSettings && status !== null && (
        <MatrixSettingsDialog
          status={status}
          onClose={() => setShowSettings(false)}
        />
      )}

      {error !== null && <p className="error" role="alert">{error}</p>}
    </div>
  );
}
