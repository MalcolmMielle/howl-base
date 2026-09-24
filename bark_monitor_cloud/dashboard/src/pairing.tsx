import { useState } from "react";
import type { ReactNode } from "react";

// Shared pairing copy: the Devices view and the onboarding checklist
// must show byte-identical instructions, so both render PairInstructions.

// The last-resort SSH command (no browser can reach the device):
// --config-file and --server-url are required flags (tyro kw_only),
// the pairing code is one-time.
export function pairCommand(code: string): string {
  return [
    "bark-monitor-cloud-pair \\",
    "    --config-file parameters.json \\",
    "    --server-url https://cloud.example.com \\",
    `    --pairing-code ${code}`,
  ].join("\n");
}

// Full pairing link the device wizard parses in one paste: the cloud
// address comes from this dashboard's own origin, the code from the
// fragment.
export function pairLink(code: string): string {
  return `${window.location.origin}/pair#${code}`;
}

function CopyButton({
  text,
  label,
}: {
  text: string;
  label: string;
}): ReactNode {
  const [copied, setCopied] = useState(false);
  const copy = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard API unavailable (plain http, permissions): the
      // text remains selectable below.
      setCopied(false);
    }
  };
  return (
    <button type="button" className="subtle" onClick={copy}>
      {copied ? "Copied ✓" : label}
    </button>
  );
}

export function PairInstructions({ code }: { code: string }): ReactNode {
  return (
    <>
      <p>Open the pairing wizard on the device — the way in depends on where the monitor runs:</p>
      <ul className="pair-ways">
        <li>
          <strong>Desktop:</strong> pick <em>Bark Monitor — Pair with
          cloud</em> in the applications menu (or run{" "}
          <code>bark-monitor-cloud-pair-gui</code>).
        </li>
        <li>
          <strong>Headless (a Pi):</strong> from any device on the same
          network — your phone, your laptop — open{" "}
          <code>http://&lt;device&gt;:8899</code> in a browser, e.g.{" "}
          <code>http://raspberrypi.local:8899</code>. No terminal on the
          device needed.
        </li>
      </ul>
      <p>Then paste this into the wizard:</p>
      <div className="pair-actions">
        <code className="pairing-code">{pairLink(code)}</code>
        <CopyButton text={pairLink(code)} label="Copy pairing link" />
      </div>
      <p className="fine">
        The link carries the code and the cloud address; pasting just
        the code <code>{code}</code> works too (the wizard then asks
        for the cloud address). It works once and expires in 60
        minutes.
      </p>
      <details className="headless-pair">
        <summary>Cannot reach that address (SSH only)?</summary>
        <p>Run this on the device instead:</p>
        <pre className="pair-command">
          <code>{pairCommand(code)}</code>
        </pre>
        <div className="pair-actions">
          <CopyButton text={pairCommand(code)} label="Copy command" />
        </div>
      </details>
    </>
  );
}
