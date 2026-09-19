import type { ReactNode } from "react";
import { Laptop, PiBoard } from "./art";

const DOCS = "https://malcolmmielle.codeberg.page/bark_monitor/@pages";

/* The laptop-vs-Pi choice from the landing page, compact enough for
   the onboarding checklist and the Devices empty state. A device is
   one bark monitor — either one, the dashboard does not care. */
export function DevicePaths(): ReactNode {
  return (
    <section className="device-paths" aria-label="What a device can be">
      <div className="card hw-card">
        <Laptop />
        <h4>Your laptop or mini PC</h4>
        <p>
          Built-in or USB mic: <code>pip install bark-monitor</code> —
          nothing to buy.
        </p>
        <span className="price">CHF 0</span>
        <p className="path-cta">
          <a href={`${DOCS}/install/`}>Install guide →</a>
        </p>
      </div>
      <div className="card hw-card">
        <PiBoard />
        <h4>Or a Raspberry Pi kit</h4>
        <p>
          Pi 4 or 5 + USB mic: <code>snap install bark-monitor</code>.
        </p>
        <span className="price">≈ CHF 60</span>
        <p className="path-cta">
          <a href={`${DOCS}/hardware/`}>What to buy →</a>
        </p>
      </div>
    </section>
  );
}
