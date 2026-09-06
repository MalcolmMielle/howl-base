import type { ReactNode } from "react";
import type { DeviceOut } from "./api";

interface DevicePickerProps {
  devices: DeviceOut[];
  selectedIds: number[];
  onChange: (ids: number[]) => void;
  id: string;
}

/**
 * Multi-select device chips: "All" plus one pill per device. The same
 * visual language as the History range chips. Selecting devices
 * determines what the stats aggregate over; "All" is the default.
 *
 * Toggle semantics: while every device is selected (the "All" state),
 * clicking a chip narrows the selection to that one device. Toggling
 * it off instead would leave the *other* devices highlighted, which
 * reads as "clicking this device selected the others". Once a strict
 * subset is selected, chips toggle normally: click adds, click again
 * removes, and the selection never drops to empty.
 */
export function DevicePicker({
  devices,
  selectedIds,
  onChange,
  id,
}: DevicePickerProps): ReactNode {
  if (devices.length === 0) {
    return null;
  }
  const allSelected =
    selectedIds.length === devices.length && devices.length > 0;
  const toggle = (deviceId: number): void => {
    if (allSelected) {
      // All -> one: narrow, don't toggle. Toggling off from here is
      // what made a click feel like it selected every other device.
      onChange([deviceId]);
      return;
    }
    if (selectedIds.includes(deviceId)) {
      const next = selectedIds.filter((d) => d !== deviceId);
      // never leave the selection empty: keep at least one device
      onChange(next.length === 0 ? [deviceId] : next);
    } else {
      onChange([...selectedIds, deviceId].sort((a, b) => a - b));
    }
  };
  return (
    <div className="device-picker" role="group" aria-label="Devices">
      <button
        type="button"
        id={`${id}-all`}
        className={allSelected ? "range-btn active" : "range-btn"}
        aria-pressed={allSelected}
        onClick={() => {
          onChange(devices.map((d) => d.id));
        }}
      >
        All
      </button>
      {devices.map((device) => (
        <button
          key={device.id}
          type="button"
          id={`${id}-${device.id}`}
          className={
            selectedIds.includes(device.id)
              ? "range-btn active"
              : "range-btn"
          }
          aria-pressed={selectedIds.includes(device.id)}
          onClick={() => {
            toggle(device.id);
          }}
        >
          {device.name}
        </button>
      ))}
    </div>
  );
}
