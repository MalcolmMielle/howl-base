import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import {
  emailStatus,
  matrixStatus,
  newPairingCode,
  setEmailNotify,
  unlinkMatrix,
  type DeviceOut,
  type EmailNotifyStatus,
  type MatrixStatus,
} from "./api";

interface NotificationsProps {
  devices: DeviceOut[];
  onDevicesChanged: () => void;
}

// The notification channels this dashboard can configure. Matrix and
// email are live; web push lands later in the same shape.
const CHANNELS = [
  { id: "matrix", label: "Matrix" },
  { id: "email", label: "Email" },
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
  const [mailStatus, setMailStatus] = useState<EmailNotifyStatus | null>(null);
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
    emailStatus()
      .then((body: EmailNotifyStatus): void => setMailStatus(body))
      .catch(() => setMailStatus(null));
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

  // The browser knows the user's IANA zone; the server schedules the
  // daily digest at their local hour, not the server's.
  const browserTz = (): string => {
    try {
      return Intl.DateTimeFormat().resolvedOptions().timeZone ?? "";
    } catch {
      return "";
    }
  };

  const changeEmail = async (
    enabled: boolean,
    digestTime?: string
  ): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      setMailStatus(await setEmailNotify(enabled, digestTime, browserTz()));
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Could not change email notifications"
      );
    } finally {
      setBusy(false);
    }
  };

  // State line under the channel name on each card.
  const channelState = (id: ChannelId): { text: string; on: boolean } => {
    if (id === "matrix") {
      if (status === null) {
        return { text: "Loading…", on: false };
      }
      if (!status.configured) {
        return { text: "Not available", on: false };
      }
      return status.linked
        ? { text: "Connected", on: true }
        : { text: "Not connected", on: false };
    }
    if (mailStatus === null) {
      return { text: "Loading…", on: false };
    }
    if (!mailStatus.configured) {
      return { text: "Not available", on: false };
    }
    return mailStatus.enabled
      ? { text: "Enabled", on: true }
      : { text: "Disabled", on: false };
  };

  const renderEmailPanel = (): ReactNode => {
    if (mailStatus === null) {
      return (
        <p className="fine">
          Could not load the email notification status — the server may
          predate the email channel. Restart the API process if it was
          updated.
        </p>
      );
    }
    if (!mailStatus.configured) {
      return (
        <p className="fine">
          This server has no SMTP relay configured, so bark summaries
          cannot be emailed. Ask the operator to set{" "}
          <code>BARK_CLOUD_SMTP_URL</code>.
        </p>
      );
    }
    if (mailStatus.enabled) {
      // Defensive parse: an older backend predates digest_time.
      const match = /^(\d{2}):(\d{2})$/.exec(mailStatus.digest_time ?? "");
      const digestHour = match !== null ? Number(match[1]) : 8;
      const digestMinute = match !== null ? Number(match[2]) : 0;
      // The minute select works in 5-minute steps: snap the stored
      // value to the nearest one it can display.
      const shownMinute = Math.min(55, Math.round(digestMinute / 5) * 5);
      return (
        <>
          <p>
            A daily barking summary is emailed to{" "}
            <code>{mailStatus.email}</code> — one digest per day at
            most, with everything the dog did folded in.
          </p>
          <div className="digest-schedule">
            <label htmlFor="digest-hour">Arrives daily at</label>
            <select
              id="digest-hour"
              value={String(digestHour).padStart(2, "0")}
              onChange={(event) =>
                changeEmail(true, `${event.target.value}:${String(digestMinute).padStart(2, "0")}`)
              }
              disabled={busy}
            >
              {Array.from({ length: 24 }, (_, h) => (
                <option key={h} value={String(h).padStart(2, "0")}>
                  {String(h).padStart(2, "0")}
                </option>
              ))}
            </select>
            <span>:</span>
            <select
              id="digest-minute"
              value={String(shownMinute).padStart(2, "0")}
              onChange={(event) =>
                changeEmail(true, `${String(digestHour).padStart(2, "0")}:${event.target.value}`)
              }
              disabled={busy}
            >
              {Array.from({ length: 12 }, (_, m) => (
                <option key={m} value={String(m * 5).padStart(2, "0")}>
                  {String(m * 5).padStart(2, "0")}
                </option>
              ))}
            </select>
            <span className="fine">
              · {mailStatus.digest_tz ?? "UTC"} time
            </span>
          </div>
          <button
            type="button"
            className="danger subtle"
            onClick={() => changeEmail(false)}
            disabled={busy}
          >
            Disable email notifications
          </button>
        </>
      );
    }
    return (
      <>
        <p>
          Get a daily barking summary by email, sent to{" "}
          <code>{mailStatus.email}</code> — one message per day at your
          local 08:00 (changeable once enabled).
        </p>
        <button
          type="button"
          onClick={() =>
            changeEmail(true, mailStatus.digest_time ?? "08:00")
          }
          disabled={busy}
        >
          Enable email notifications
        </button>
      </>
    );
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
          role="tablist"
          aria-label="Notification channel"
        >
          {CHANNELS.map((entry) => {
            const state = channelState(entry.id);
            return (
              <button
                key={entry.id}
                type="button"
                role="tab"
                id={`channel-tab-${entry.id}`}
                aria-selected={channel === entry.id}
                aria-controls="channel-panel"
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
                    state.on ? "channel-state connected" : "channel-state"
                  }
                >
                  {state.text}
                </span>
              </button>
            );
          })}
        </div>
        <div
          className="channel-panel"
          role="tabpanel"
          id="channel-panel"
          aria-labelledby={`channel-tab-${channel}`}
        >
          {channel === "matrix" ? renderMatrixPanel() : renderEmailPanel()}
          {channel === "matrix" && (
            <div className="channel-actions">
              <button
                type="button"
                className="subtle"
                onClick={() => setShowSettings(true)}
              >
                Matrix settings…
              </button>
            </div>
          )}
        </div>
      </div>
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
