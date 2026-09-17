import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import {
  activities,
  downloadEvidencePdf,
  days,
  integrity,
  type Activity,
  type DeviceOut,
  type Integrity,
} from "./api";
import { DevicePicker } from "./device_picker";
import { Onboarding } from "./onboarding";

interface TodayProps {
  devices: DeviceOut[] | null;
  selectedIds: number[];
  onChange: (ids: number[]) => void;
  // Onboarding: refresh the device list (the checklist polls it while
  // pairing / first sync are pending) and select a device created
  // through its dialog.
  onDevicesChanged: () => void;
  onDeviceCreated: (id: number) => void;
}

function localDay(): string {
  // Device day keys are device-local %Y-%m-%d; the browser is a
  // reasonable proxy for "today" for the device at home.
  const now = new Date();
  const pad = (n: number): string => `${n}`.padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function formatSeconds(total: number): string {
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  if (minutes === 0) {
    return `${seconds}s`;
  }
  return `${minutes}m ${seconds.toString().padStart(2, "0")}s`;
}

export function Today({
  devices,
  selectedIds,
  onChange,
  onDevicesChanged,
  onDeviceCreated,
}: TodayProps): ReactNode {
  const [dayTotals, setDayTotals] = useState<Record<string, number> | null>(null);
  const [feed, setFeed] = useState<Activity[] | null>(null);
  const [chain, setChain] = useState<Integrity | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [pdfMessage, setPdfMessage] = useState<string | null>(null);

  const selectionKey = useMemo(
    () => [...selectedIds].sort((a, b) => a - b).join(","),
    [selectedIds]
  );

  const onEvidence = async (hash: string, deviceId: number): Promise<void> => {
    setPdfMessage(null);
    try {
      await downloadEvidencePdf(
        `/api/evidence/${deviceId}/${hash}`,
        `bark-evidence-${hash.slice(0, 12)}.pdf`,
      );
    } catch (err) {
      const message =
        err instanceof Error && typeof err.message === "string"
          ? err.message
          : "Failed to build PDF";
      setPdfMessage(message);
    }
  };

  useEffect(() => {
    if (selectedIds.length === 0) {
      return;
    }
    const ids = selectionKey.split(",").map(Number);
    setError(null);
    setPdfMessage(null);
    setDayTotals(null);
    setFeed(null);
    setChain(null);
    Promise.all([
      days(ids),
      activities(ids, 20),
      integrity(ids),
    ])
      .then(([d, a, i]: [Record<string, number>, Activity[], Integrity]) => {
        setDayTotals(d);
        setFeed(a);
        setChain(i);
      })
      .catch((err: unknown) => {
        setError(err instanceof Error ? err.message : "Failed to load");
      });
  }, [selectionKey, reloadKey]);

  const reload = (): void => {
    setReloadKey((k) => k + 1);
  };

  const todaySeconds = useMemo(() => {
    if (dayTotals === null) {
      return null;
    }
    return dayTotals[localDay()] ?? 0;
  }, [dayTotals]);

  // devices: null = still loading, [] = loaded and empty — different
  // things; empty hands over to the onboarding checklist.
  if (devices === null) {
    return (
      <div className="view">
        <h2>Today</h2>
        <p className="fine">Loading devices…</p>
      </div>
    );
  }

  if (devices.length === 0) {
    return (
      <div className="view">
        <h2>Today</h2>
        <Onboarding
          devices={devices}
          onDevicesChanged={onDevicesChanged}
          onDeviceCreated={onDeviceCreated}
        />
      </div>
    );
  }

  const selectionLabel =
    selectedIds.length === devices.length
      ? null
      : devices
          .filter((d) => selectedIds.includes(d.id))
          .map((d) => d.name)
          .join(", ");

  return (
    <div className="view">
      <h2>Today</h2>
      <Onboarding
        devices={devices}
        onDevicesChanged={onDevicesChanged}
        onDeviceCreated={onDeviceCreated}
      />
      {devices.length > 1 && (
        <DevicePicker
          devices={devices}
          selectedIds={selectedIds}
          onChange={onChange}
          id="today-device"
        />
      )}
      {selectionLabel !== null && (
        <p className="fine selection-note">
          Showing: {selectionLabel}
        </p>
      )}

      {error !== null && (
        <div className="error-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="subtle linklike" onClick={reload}>
            Retry
          </button>
        </div>
      )}

      <div className="stat-cards">
        <div className="card stat">
          <p className="stat-value">
            {todaySeconds === null ? "…" : formatSeconds(todaySeconds)}
          </p>
          <p className="stat-label">barked today</p>
        </div>
        <div className="card stat">
          <p className="stat-value">
            {chain === null ? "…" : chain.event_count}
          </p>
          <p className="stat-label">events mirrored</p>
        </div>
        <div className="card stat">
          <p className="stat-value">
            {chain === null ? "…" : chain.verified ? "verified ✓" : "BROKEN ✗"}
          </p>
          <p className="stat-label">chain integrity</p>
        </div>
        {chain !== null && chain.verified && (
          <div className="card stat">
            <p className="stat-value small">{chain.head_hash?.slice(0, 16)}…</p>
            <p className="stat-label">chain head</p>
          </div>
        )}
      </div>

      <h3>Recent activity</h3>
      {feed === null ? (
        error !== null ? (
          <p className="fine">
            Could not load activity —{" "}
            <button type="button" className="linklike" onClick={reload}>
              retry
            </button>
            .
          </p>
        ) : (
          <p className="fine">Loading…</p>
        )
      ) : feed.length === 0 ? (
        <p className="fine">
          No activity mirrored yet — the device pushes when it can reach the
          cloud.
        </p>
      ) : (
        <ul className="activity-feed">
          {feed.map((a) => (
            <li key={a.timestamp}>
              <span className="activity-time">
                {new Date(a.timestamp).toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                })}
              </span>
              <span className="activity-label">{a.label}</span>
              {a.seconds > 0 && (
                <span className="activity-seconds">{formatSeconds(a.seconds)}</span>
              )}
              <button
                type="button"
                className="subtle linklike"
                onClick={() => onEvidence(a.hash, a.device_id)}
              >
                Evidence PDF
              </button>
            </li>
          ))}
        </ul>
      )}
      {pdfMessage !== null && (
        <p className="fine error-note">{pdfMessage}</p>
      )}
    </div>
  );
}
