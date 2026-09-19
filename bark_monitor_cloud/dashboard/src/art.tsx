import type { ReactNode } from "react";

/* Hand-drawn SVG art for the landing page. Inline components on
   purpose: no extra requests, nothing loaded from third parties,
   and the whole set gzips to a couple of kB. */

/* --- Hardware illustrations ----------------------------------------- */

export function PiBoard(): ReactNode {
  return (
    <svg viewBox="0 0 120 90" role="img" aria-label="Raspberry Pi board">
      <rect x="12" y="16" width="96" height="56" rx="5" fill="#2f7d4f" />
      <rect
        x="12"
        y="16"
        width="96"
        height="56"
        rx="5"
        fill="none"
        stroke="#1d5c39"
        strokeWidth="2"
      />
      <rect x="18" y="11" width="44" height="10" rx="1.5" fill="#1c1c1c" />
      {Array.from({ length: 8 }, (_, i) => (
        <rect key={i} x={20 + i * 5} y="13.5" width="2.4" height="5" fill="#e0b84c" />
      ))}
      <rect x="78" y="21" width="28" height="9" rx="2.5" fill="#d9dde0" stroke="#aab1b6" />
      <rect x="78" y="35" width="28" height="9" rx="2.5" fill="#d9dde0" stroke="#aab1b6" />
      <rect x="88" y="52" width="18" height="7" rx="3.5" fill="#c9ced2" />
      <rect x="42" y="32" width="24" height="24" rx="2" fill="#141414" />
      <rect x="47" y="37" width="14" height="14" rx="1.5" fill="#2b2b2b" />
      <circle cx="70" cy="22" r="2.4" fill="#ff5449" />
      <circle cx="70" cy="30" r="2.4" fill="#5ad469" />
    </svg>
  );
}

export function UsbMic(): ReactNode {
  return (
    <svg viewBox="0 0 120 90" role="img" aria-label="USB microphone">
      <rect x="44" y="7" width="32" height="42" rx="16" fill="#2b2723" />
      {[0, 1, 2, 3].map((i) => (
        <rect key={i} x="50" y={15 + i * 6} width="20" height="2" rx="1" fill="#6f655c" />
      ))}
      <rect x="41" y="45" width="38" height="6" rx="3" fill="#d9dde0" />
      <rect x="50" y="51" width="20" height="8" rx="3" fill="#6f655c" />
      <path
        d="M60 59 C60 72, 70 77, 84 77 H94"
        fill="none"
        stroke="#6f655c"
        strokeWidth="4"
        strokeLinecap="round"
      />
      <rect x="92" y="70" width="20" height="13" rx="2" fill="#d9dde0" stroke="#aab1b6" strokeWidth="1.5" />
    </svg>
  );
}

export function SdCard(): ReactNode {
  return (
    <svg viewBox="0 0 120 90" role="img" aria-label="microSD card">
      <path
        d="M50 12 h16 l12 12 v46 a4 4 0 0 1 -4 4 H54 a4 4 0 0 1 -4 -4 V16 a4 4 0 0 1 4 -4 z"
        fill="#3b4a5c"
      />
      {[0, 1, 2, 3, 4].map((i) => (
        <rect key={i} x={52 + i * 5.6} y="14" width="3.4" height="9" rx="0.8" fill="#e0b84c" />
      ))}
      <rect x="56" y="34" width="22" height="15" rx="2" fill="#e9edf2" />
      <circle cx="61" cy="41.5" r="2.5" fill="#e65100" />
    </svg>
  );
}

export function PowerSupply(): ReactNode {
  return (
    <svg viewBox="0 0 120 90" role="img" aria-label="USB power supply">
      <rect x="51" y="7" width="5" height="13" rx="1.5" fill="#c9ced2" />
      <rect x="68" y="7" width="5" height="13" rx="1.5" fill="#c9ced2" />
      <rect x="44" y="17" width="36" height="27" rx="7" fill="#f4f1ed" stroke="#d8cfc5" strokeWidth="2" />
      <rect x="51" y="33" width="22" height="3.5" rx="1.75" fill="#e65100" />
      <path
        d="M62 44 C62 62, 72 68, 86 68 H96"
        fill="none"
        stroke="#6f655c"
        strokeWidth="4"
        strokeLinecap="round"
      />
      <rect x="94" y="61" width="20" height="13" rx="2" fill="#d9dde0" stroke="#aab1b6" strokeWidth="1.5" />
    </svg>
  );
}

export function Laptop(): ReactNode {
  return (
    <svg viewBox="0 0 120 90" role="img" aria-label="Laptop showing bark history bars">
      <rect x="24" y="8" width="72" height="46" rx="4" fill="#2b2723" />
      <rect x="29" y="13" width="62" height="36" rx="1.5" fill="#34404e" />
      <circle cx="60" cy="10.5" r="1.2" fill="#6f655c" />
      <rect x="36" y="33" width="5" height="10" rx="1" fill="#e65100" />
      <rect x="44" y="27" width="5" height="16" rx="1" fill="#e65100" />
      <rect x="52" y="37" width="5" height="6" rx="1" fill="#e65100" />
      <rect x="60" y="29" width="5" height="14" rx="1" fill="#e65100" />
      <rect x="68" y="23" width="5" height="20" rx="1" fill="#e65100" />
      <rect x="76" y="34" width="5" height="9" rx="1" fill="#e65100" />
      <rect x="84" y="27" width="5" height="16" rx="1" fill="#e65100" />
      <rect x="12" y="54" width="96" height="10" rx="5" fill="#d9dde0" stroke="#aab1b6" strokeWidth="1.5" />
      <rect x="48" y="54" width="24" height="3" rx="1.5" fill="#c3c9cd" />
    </svg>
  );
}

/* --- Small line icons (stroke inherits currentColor) ------------------ */

function icon(props: {
  children: ReactNode;
  label?: string;
}): ReactNode {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      role={props.label === undefined ? undefined : "img"}
      aria-label={props.label}
      aria-hidden={props.label === undefined ? true : undefined}
    >
      {props.children}
    </svg>
  );
}

export function PiIcon(): ReactNode {
  return icon({
    children: (
      <>
        <rect x="5" y="7" width="14" height="12" rx="1.5" />
        <path d="M8 7 V4 M12 7 V4 M16 7 V4 M9 12 h6 M9 15 h3" />
      </>
    ),
  });
}

export function HomeAssistantIcon(): ReactNode {
  return icon({
    children: (
      <>
        <path d="M4.5 11.5 L12 4.5 l7.5 7 V20 h-4.5 v-5.5 h-6 V20 H4.5 Z" />
        <circle cx="12" cy="12.5" r="1.2" fill="currentColor" stroke="none" />
      </>
    ),
  });
}

export function ContainerIcon(): ReactNode {
  return icon({
    children: (
      <>
        <rect x="3.5" y="13.5" width="7" height="7" rx="0.5" />
        <rect x="13.5" y="13.5" width="7" height="7" rx="0.5" />
        <rect x="8.5" y="3.5" width="7" height="7" rx="0.5" />
      </>
    ),
  });
}

export function ShieldIcon(): ReactNode {
  return icon({
    children: (
      <>
        <path d="M12 3 l8 3 v6 c0 5 -3.5 8 -8 9 c-4.5 -1 -8 -4 -8 -9 V6 Z" />
        <path d="M8.5 12 l2.5 2.5 4.5 -5" />
      </>
    ),
  });
}

export function WaveIcon(): ReactNode {
  return icon({
    children: (
      <path d="M2.5 12.5 h3 l2 -6 3 12 3 -9 1.5 3 h6.5" />
    ),
  });
}

export function LockIcon(): ReactNode {
  return icon({
    children: (
      <>
        <rect x="5" y="10.5" width="14" height="9.5" rx="2" />
        <path d="M8 10.5 V7.5 a4 4 0 0 1 8 0 v3" />
      </>
    ),
  });
}
