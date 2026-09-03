import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { activities, days, integrity, type Activity, type DeviceOut, type Integrity } from "./api";

interface TodayProps {
  devices: DeviceOut[];
  selectedId: number | null;
  onSelect: (id: number) => void;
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

export function Today({ devices, selectedId, onSelect }: TodayProps): ReactNode {
  const [dayTotals, setDayTotals] = useState<Record<string, number> | null>(null);
  const [feed, setFeed] = useState<Activity[] | null>(null);
  const [chain, setChain] = useState<Integrity | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (selectedId === null) {
      return;
    }
    setError(null);
    setDayTotals(null);
    setFeed(null);
    setChain(null);
    Promise.all([
      days(selectedId),
      activities(selectedId, 20),
      integrity(selectedId),
    ])
      .then(([d, a, i]: [Record<string, number>, Activity[], Integrity]) => {
        setDayTotals(d);
        setFeed(a);
        setChain(i);
      })
      .catch((err: unknown) => {
        setError(err instanceof Error ? err.message : "Failed to load");
      });
  }, [selectedId]);

  const todaySeconds = useMemo(() => {
    if (dayTotals === null) {
      return null;
    }
    return dayTotals[localDay()] ?? 0;
  }, [dayTotals]);

  if (devices.length === 0) {
    return (
      <div className="view">
        <h2>Today</h2>
        <p>
          No devices yet. <a href="#/devices">Pair your first device</a>.
        </p>
      </div>
    );
  }

  return (
    <div className="view">
      <h2>Today</h2>
      {devices.length > 1 && (
        <div className="device-picker">
          <label htmlFor="device">Device</label>
          <select
            id="device"
            value={selectedId ?? ""}
            onChange={(e) => onSelect(Number(e.target.value))}
          >
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </div>
      )}

      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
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
        <p className="fine">Loading…</p>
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
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
