import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { days, integrity, type DeviceOut, type Integrity } from "./api";
import { DevicePicker } from "./device_picker";

interface HistoryProps {
  devices: DeviceOut[] | null;
  selectedIds: number[];
  onChange: (ids: number[]) => void;
}

/** Build the trailing N day keys ending today (device-local format). */
function trailingDays(n: number): string[] {
  const today = new Date();
  const out: string[] = [];
  for (let i = n - 1; i >= 0; i -= 1) {
    const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() - i);
    const pad = (v: number): string => `${v}`.padStart(2, "0");
    out.push(`${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`);
  }
  return out;
}

function formatMinutes(seconds: number): string {
  if (seconds < 60) {
    return `${seconds}s`;
  }
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}m${s > 0 ? ` ${s}s` : ""}`;
}

export function History({ devices, selectedIds, onChange }: HistoryProps): ReactNode {
  const [dayTotals, setDayTotals] = useState<Record<string, number> | null>(null);
  const [chain, setChain] = useState<Integrity | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [range, setRange] = useState(7);
  const [reloadKey, setReloadKey] = useState(0);

  const selectionKey = useMemo(
    () => [...selectedIds].sort((a, b) => a - b).join(","),
    [selectedIds]
  );

  useEffect(() => {
    if (selectedIds.length === 0) {
      return;
    }
    const ids = selectionKey.split(",").map(Number);
    setError(null);
    setDayTotals(null);
    setChain(null);
    Promise.all([days(ids), integrity(ids)])
      .then(([d, i]: [Record<string, number>, Integrity]) => {
        setDayTotals(d);
        setChain(i);
      })
      .catch((err: unknown) => {
        setError(err instanceof Error ? err.message : "Failed to load");
      });
  }, [selectionKey, reloadKey]);

  const reload = (): void => {
    setReloadKey((k) => k + 1);
  };

  const series = useMemo(() => {
    if (dayTotals === null) {
      return null;
    }
    return trailingDays(range).map((day) => ({
      day,
      seconds: dayTotals[day] ?? 0,
    }));
  }, [dayTotals, range]);

  // devices: null = still loading, [] = loaded and empty.
  if (devices === null) {
    return (
      <div className="view">
        <h2>History</h2>
        <p className="fine">Loading devices…</p>
      </div>
    );
  }

  if (devices.length === 0) {
    return (
      <div className="view">
        <h2>History</h2>
        <p>
          No devices yet. <a href="#/devices">Pair your first device</a>.
        </p>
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

  const maxSeconds = series === null ? 1 : Math.max(1, ...series.map((s) => s.seconds));
  const totalSeconds =
    series === null ? 0 : series.reduce((acc, s) => acc + s.seconds, 0);

  return (
    <div className="view">
      <h2>History</h2>
      {devices.length > 1 && (
        <DevicePicker
          devices={devices}
          selectedIds={selectedIds}
          onChange={onChange}
          id="hist-device"
        />
      )}

      {selectionLabel !== null && (
        <p className="fine selection-note">Showing: {selectionLabel}</p>
      )}

      {error !== null && (
        <div className="error-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="subtle linklike" onClick={reload}>
            Retry
          </button>
        </div>
      )}

      <div className="range-picker">
        {[7, 14, 30].map((r) => (
          <button
            key={r}
            type="button"
            className={r === range ? "range-btn active" : "range-btn"}
            onClick={() => setRange(r)}
          >
            {r} days
          </button>
        ))}
      </div>

      {series === null ? (
        <p className="fine">Loading…</p>
      ) : (
        <>
          <div className="chart card">
            <svg
              viewBox={`0 0 ${series.length * 24 + 24} 140`}
              preserveAspectRatio="xMidYMid meet"
              role="img"
              aria-label="Barking seconds per day"
            >
              {series.map((s, i) => {
                const barHeight = (s.seconds / maxSeconds) * 100;
                const x = 12 + i * 24;
                return (
                  <g key={s.day}>
                    <rect
                      x={x}
                      y={110 - barHeight}
                      width="16"
                      height={Math.max(barHeight, s.seconds > 0 ? 2 : 0.5)}
                      className="bar"
                    />
                    <text x={x + 8} y={126} className="bar-day">
                      {s.day.slice(8, 10)}
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>
          <p className="chart-summary">
            {formatMinutes(totalSeconds)} over the last {range} days ·{" "}
            {chain !== null && chain.verified
              ? "chain verified ✓"
              : chain !== null
                ? "CHAIN BROKEN ✗"
                : "…"}
          </p>
        </>
      )}
    </div>
  );
}
