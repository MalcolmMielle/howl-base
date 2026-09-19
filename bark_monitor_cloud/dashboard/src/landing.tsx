import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { requestMagicLink } from "./api";
import {
  ContainerIcon,
  HomeAssistantIcon,
  Laptop,
  LockIcon,
  PiBoard,
  PiIcon,
  PowerSupply,
  SdCard,
  ShieldIcon,
  UsbMic,
  WaveIcon,
} from "./art";

const DOCS = "https://malcolmmielle.codeberg.page/bark_monitor/@pages";

export function Landing(): ReactNode {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [delivery, setDelivery] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await requestMagicLink(email);
      setDelivery(result.delivery ?? "log");
      setSent(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="landing">
      <section className="hero">
        <div className="hero-copy">
          <p className="kicker">
            A CHF 60 Raspberry Pi — or the laptop you already own · free
            plan included
          </p>
          <h1>
            Is your dog <em>actually</em> noisy?
          </h1>
          <p className="hero-pitch">
            The bark monitor listens on a small device at home and keeps a
            tamper-evident log of every bark. This dashboard shows you the
            truth — with numbers you can prove.
          </p>
          <ol className="steps">
            <li>
              <strong>Record.</strong> A neural network detects barks, fully
              offline, on hardware you own.
            </li>
            <li>
              <strong>Pair.</strong> One pairing code links the device to this
              dashboard. Your data syncs automatically.
            </li>
            <li>
              <strong>Proof.</strong> Every event is hash-chained: what you
              see here is exactly what the device measured.
            </li>
          </ol>
        </div>

        <section className="card signin" id="signin">
          <h2>Try it free</h2>
          <p>
            No passwords, no credit card: you get a one-time sign-in link by
            email.
          </p>
          {sent ? (
            <div className="ok" role="status">
              {delivery === "smtp" ? (
                <p>
                  Check your inbox — the link is valid for 30 minutes. If it
                  does not arrive, check your spam folder.
                </p>
              ) : (
                <p>
                  No email server is configured, so the link was printed to
                  the server log instead of being sent. Ask whoever runs the
                  backend for it — or set <code>BARK_CLOUD_SMTP_URL</code> to
                  deliver real email.
                </p>
              )}
            </div>
          ) : (
            <form onSubmit={submit}>
              <label htmlFor="email">Email</label>
              <input
                id="email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                autoComplete="email"
              />
              <button type="submit" disabled={busy}>
                {busy ? "Sending…" : "Email me a sign-in link"}
              </button>
              {error !== null && (
                <p className="error" role="alert">
                  {error}
                </p>
              )}
            </form>
          )}
        </section>
      </section>

      <h2 id="needs">What you need</h2>
      <p className="section-sub">
        Pick one path — both run the same monitor, no hub, no subscription
        hardware.
      </p>
      <section className="hw-paths">
        <div className="card hw-path hw-path-zero">
          <h3>Use what you own</h3>
          <p className="path-sub">
            Any laptop or mini PC with a microphone is a fully working
            monitor.
          </p>
          <div className="hw-solo">
            <Laptop />
            <p className="hw-solo-price">CHF 0</p>
            <p className="hw-solo-note">
              Built-in or USB mic — nothing to buy.
            </p>
            <pre className="hw-solo-cmd">
              <code>pip install bark-monitor</code>
            </pre>
            <a className="btn-link" href={`${DOCS}/install/`}>
              Install guide
            </a>
          </div>
        </div>
        <div className="card hw-path">
          <h3>Or buy the tiny kit</h3>
          <p className="path-sub">
            Four parts, about CHF 60 — yours, not rented.
          </p>
          <section className="hw-grid">
            <div className="hw-card">
              <PiBoard />
              <h4>Raspberry Pi 4 or 5</h4>
              <p>2 GB is plenty. It does all the listening, fully offline.</p>
              <span className="price">~CHF 40</span>
            </div>
            <div className="hw-card">
              <UsbMic />
              <h4>Any USB microphone</h4>
              <p>The tested one costs a tenner; anything Linux sees works.</p>
              <span className="price">~CHF 10</span>
            </div>
            <div className="hw-card">
              <SdCard />
              <h4>microSD card</h4>
              <p>16 GB. Holds the system and your local log.</p>
              <span className="price">~CHF 5</span>
            </div>
            <div className="hw-card">
              <PowerSupply />
              <h4>Power supply</h4>
              <p>The official one for your Pi model.</p>
              <span className="price">~CHF 10</span>
            </div>
          </section>
          <p className="path-cta">
            <a href={`${DOCS}/hardware/`}>
              We tell you exactly what to buy →
            </a>
          </p>
        </div>
      </section>

      <h2>Install it your way</h2>
      <p className="section-sub">
        The same monitor, wherever a microphone fits.
      </p>
      <section className="features">
        <div className="card install-card">
          <span className="icon-chip">
            <PiIcon />
          </span>
          <h3>Raspberry Pi</h3>
          <p>
            One command: <code>snap install bark-monitor</code>. Tested on a
            Pi 4 — the default setup.
          </p>
        </div>
        <div className="card install-card">
          <span className="icon-chip">
            <HomeAssistantIcon />
          </span>
          <h3>Home Assistant add-on</h3>
          <p>
            One click on the Pi or mini PC that already runs your smart
            home. <em>Coming soon.</em>
          </p>
        </div>
        <div className="card install-card">
          <span className="icon-chip">
            <ContainerIcon />
          </span>
          <h3>Docker image</h3>
          <p>
            One image for mini PCs, NAS boxes and old laptops with a USB
            mic. <em>Coming soon.</em>
          </p>
        </div>
      </section>

      <h2>Simple pricing</h2>
      <p className="section-sub">
        Start free, upgrade only if you need more. Both plans run on the
        same hardware — your Pi keeps recording either way.
      </p>
      <section className="plans">
        <div className="card plan">
          <h3>Free</h3>
          <p className="plan-price">CHF 0</p>
          <ul>
            <li>1 device</li>
            <li>7-day history</li>
            <li>1 evidence PDF / month</li>
          </ul>
          <a className="btn-link subtle" href="#signin">
            Start free
          </a>
        </div>
        <div className="card plan pro">
          <h3>Pro</h3>
          <p className="plan-price">
            €5<span> /month, cancel anytime</span>
          </p>
          <ul>
            <li>10 devices</li>
            <li>90-day history</li>
            <li>40 evidence PDFs / month</li>
          </ul>
          <a className="btn-link" href="#signin">
            Start free, upgrade later
          </a>
        </div>
      </section>

      <h2>Why it is different</h2>
      <section className="features">
        <div className="card feature-card">
          <span className="icon-chip">
            <ShieldIcon />
          </span>
          <h3>Tamper-evident by design</h3>
          <p>
            Events are hash-chained on the device and re-verified on
            arrival: no one can quietly rewrite history.
          </p>
        </div>
        <div className="card feature-card">
          <span className="icon-chip">
            <WaveIcon />
          </span>
          <h3>Real numbers</h3>
          <p>
            The detector knows a bark from a meow — and a passing truck. You
            get barking seconds, not noise.
          </p>
        </div>
        <div className="card feature-card">
          <span className="icon-chip">
            <LockIcon />
          </span>
          <h3>GDPR-minimal</h3>
          <p>
            Audio stays home by default. The dashboard only mirrors events,
            and deleting your data deletes everything, for real.
          </p>
        </div>
      </section>

      <p className="fine">
        Already have a sign-in link? Open it from your inbox — it works once
        and expires after 30 minutes. After that, request a fresh one above.
      </p>
    </div>
  );
}
