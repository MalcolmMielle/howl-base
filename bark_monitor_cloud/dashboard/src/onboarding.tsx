import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import type { DeviceOut } from "./api";
import { AddDeviceDialog } from "./add_device_dialog";
import { DevicePaths } from "./device_paths";

interface OnboardingProps {
  devices: DeviceOut[];
  // Re-fetch the device list so step states advance as the devices
  // pair and their first events land (the parent owns the list).
  onDevicesChanged: () => void;
  onDeviceCreated: (id: number) => void;
}

// Step state derives from what /devices already returns. The checklist
// is about the WHOLE account, not one device — with three devices, two
// paired and one not, setup is not done:
// - step 1 done: at least one device exists.
// - step 2 done: every device is paired (its one-time pairing code
//   consumed: pairing_code is null).
// - step 3 done: every device has mirrored its first event
//   (acked_event_id > 0 — device event ids start at 1).

const SKIP_KEY = "bark-cloud-onboarding-skipped";
const DONE_KEY = "bark-cloud-onboarding-done";

// The command the pair CLI expects: --config-file and --server-url are
// required flags (tyro kw_only), the pairing code is one-time. Shared
// with the Devices view so both show byte-identical instructions.
export function pairCommand(code: string): string {
  return [
    "bark-monitor-cloud-pair \\",
    "    --config-file parameters.json \\",
    "    --server-url https://cloud.example.com \\",
    `    --pairing-code ${code}`,
  ].join("\n");
}

function plural(n: number, singular: string): string {
  return n === 1 ? singular : `${singular}s`;
}

export function Onboarding({
  devices,
  onDevicesChanged,
  onDeviceCreated,
}: OnboardingProps): ReactNode {
  // Two exits, persisted per browser:
  // - skipped: "I'll explore on my own" while setup is incomplete.
  // - acknowledged: "Got it" on the all-done card.
  const [skipped, setSkipped] = useState<boolean>(() => {
    return window.localStorage.getItem(SKIP_KEY) !== null;
  });
  const [acknowledged, setAcknowledged] = useState<boolean>(() => {
    return window.localStorage.getItem(DONE_KEY) !== null;
  });
  // A browser that only ever saw a finished account never gets the
  // celebration card — it is reserved for the browser that watched the
  // last step complete (needsSetup flipped false while mounted here).
  const [sawIncomplete, setSawIncomplete] = useState<boolean>(false);
  const [showAdd, setShowAdd] = useState(false);
  const [copied, setCopied] = useState(false);

  const someUnpaired = devices.some((d) => d.pairing_code !== null);
  const someUnsynced = devices.some((d) => d.acked_event_id === 0);
  // Setup needs doing: no devices yet, or any device still unpaired or
  // silent. This — not "zero devices" — is what keeps the checklist
  // alive: a user who created three devices and paired none still gets
  // step-by-step guidance.
  const needsSetup = devices.length === 0 || someUnpaired || someUnsynced;
  const allDone = devices.length > 0 && !needsSetup;
  const step2Done = devices.length > 0 && !someUnpaired;

  useEffect(() => {
    if (needsSetup) setSawIncomplete(true);
  }, [needsSetup]);

  // Visible while setup is incomplete (unless skipped). Once complete,
  // only the browser that watched it happen gets the all-done card,
  // until acknowledged.
  const visible = needsSetup ? !skipped : sawIncomplete && !acknowledged;

  // Fresh start re-arms the checklist: with every device gone, both
  // flags are cleared so a returning user gets guidance again.
  useEffect(() => {
    if (devices.length === 0 && (skipped || acknowledged)) {
      window.localStorage.removeItem(SKIP_KEY);
      window.localStorage.removeItem(DONE_KEY);
      setSkipped(false);
      setAcknowledged(false);
    }
  }, [devices.length, skipped, acknowledged]);

  // Poll the device list while the checklist is visible and the device
  // side can move a step forward on its own. Zero devices does not need
  // polling: devices only appear through this page's own dialog.
  const pendingRemote = devices.length > 0 && (someUnpaired || someUnsynced);
  useEffect(() => {
    if (!visible || !pendingRemote) return;
    const timer = window.setInterval(onDevicesChanged, 10_000);
    return () => window.clearInterval(timer);
  }, [visible, pendingRemote, onDevicesChanged]);

  // The first device waiting to be paired. Its code is non-null by the
  // filter, but TypeScript cannot narrow the later lookup — bind once
  // and null-check.
  const firstPending = devices.find((d) => d.pairing_code !== null);
  const pendingCode = firstPending?.pairing_code ?? null;
  const pendingCount = devices.filter((d) => d.pairing_code !== null).length;
  const pairedCount = devices.length - pendingCount;
  const syncingCount = devices.filter(
    (d) => d.pairing_code === null && d.acked_event_id > 0
  ).length;

  const copyCommand = async (): Promise<void> => {
    if (pendingCode === null) return;
    try {
      await navigator.clipboard.writeText(pairCommand(pendingCode));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard API unavailable (plain http, permissions): the
      // command remains selectable text in the <pre>.
      setCopied(false);
    }
  };

  const skip = (): void => {
    window.localStorage.setItem(SKIP_KEY, "1");
    setSkipped(true);
  };

  const gotIt = (): void => {
    window.localStorage.setItem(DONE_KEY, "1");
    setAcknowledged(true);
  };

  const stepClass = (done: boolean): string =>
    done ? "step done" : "step";

  if (!visible) {
    return null;
  }

  return (
    <section className="card onboarding" aria-label="Getting started">
      <h2>
        {devices.length === 0
          ? "Welcome — let’s set up your first device"
          : `Finish setting up your ${plural(devices.length, "device")}`}
      </h2>
      <p>
        {devices.length === 0
          ? "Three steps and your dog’s barking lands on this dashboard, tamper-evident and provable."
          : "Some devices are not paired or have not mirrored anything yet. Finish these steps and the numbers here become the truth."}
      </p>
      <ol className="checklist">
        <li className={stepClass(devices.length > 0)}>
          <span className="step-marker" aria-hidden="true">
            {devices.length > 0 ? "✓" : "1"}
          </span>
          <div className="step-body">
            <h3>Create a device</h3>
            {devices.length === 0 ? (
              <>
                <p>
                  One device = one bark monitor. Pick your path — the
                  laptop you already own, or a tiny Raspberry Pi kit.
                </p>
                <DevicePaths />
                <button
                  type="button"
                  className="primary"
                  onClick={() => setShowAdd(true)}
                >
                  + Create device
                </button>
              </>
            ) : devices.length === 1 ? (
              <p className="fine">Done — {devices[0].name} is ready.</p>
            ) : (
              <p className="fine">
                Done — {devices.length} devices created.
              </p>
            )}
          </div>
        </li>
        <li
          className={stepClass(step2Done)}
          aria-current={
            devices.length > 0 && !step2Done ? "step" : undefined
          }
        >
          <span className="step-marker" aria-hidden="true">
            {step2Done ? "✓" : "2"}
          </span>
          <div className="step-body">
            <h3>Pair {devices.length > 1 ? "them" : "it"}</h3>
            {step2Done ? (
              <p className="fine">
                Done — every device is paired and will mirror its events.
              </p>
            ) : pendingCode === null ? (
              <p className="fine">Create a device first (step 1).</p>
            ) : (
              <>
                <p>
                  Run this on your laptop or Pi to link it to this
                  dashboard:
                </p>
                <pre className="pair-command">
                  <code>{pairCommand(pendingCode)}</code>
                </pre>
                <div className="pair-actions">
                  <button
                    type="button"
                    className="subtle"
                    onClick={copyCommand}
                  >
                    {copied ? "Copied ✓" : "Copy command"}
                  </button>
                  <span className="fine">
                    The code works once, expires in 60 minutes.
                  </span>
                </div>
                {pendingCount > 1 && (
                  <p className="fine">
                    …and {pendingCount - 1} more{" "}
                    {plural(pendingCount - 1, "device")} waiting — the
                    Devices tab lists their codes.
                  </p>
                )}
              </>
            )}
          </div>
        </li>
        <li className={stepClass(allDone)}>
          <span className="step-marker" aria-hidden="true">
            {allDone ? "✓" : "3"}
          </span>
          <div className="step-body">
            <h3>Wait for the first sync</h3>
            {allDone ? (
              <p className="fine">
                Done — every device is mirroring events. Barking shows up
                here as it happens.
              </p>
            ) : !step2Done ? (
              <p className="fine">Pair every device first (step 2).</p>
            ) : (
              <p className="fine">
                {syncingCount} of {pairedCount} paired{" "}
                {plural(pairedCount, "device")}{" "}
                {syncingCount === 1 ? "is" : "are"} mirroring — the
                rest show up as they connect.
              </p>
            )}
          </div>
        </li>
      </ol>
      {allDone ? (
        <div className="ok" role="status">
          <p>All set 🎉 — the dashboard takes it from here.</p>
          <p className="fine">
            Charts, history and evidence PDFs live under the tabs above.
          </p>
          <button type="button" className="subtle" onClick={gotIt}>
            Got it
          </button>
        </div>
      ) : (
        <button type="button" className="subtle linklike" onClick={skip}>
          Skip for now — I’ll explore on my own
        </button>
      )}
      {showAdd && (
        <AddDeviceDialog
          onClose={() => setShowAdd(false)}
          onCreated={(device) => {
            setShowAdd(false);
            onDeviceCreated(device.id);
            onDevicesChanged();
          }}
        />
      )}
    </section>
  );
}
