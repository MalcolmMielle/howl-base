import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { requestMagicLink } from "./api";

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
        <h1>
          Is your dog <em>actually</em> noisy?
        </h1>
        <p>
          The bark monitor listens on a small device at home (a Raspberry Pi
          is enough) and keeps a tamper-evident log of every bark. The cloud
          dashboard mirrors that log and shows you the truth — with numbers
          you can prove.
        </p>
        <ol className="steps">
          <li>
            <strong>Record.</strong> The device detects barks with a neural
            network, fully offline. Install on a Raspberry Pi with{" "}
            <code>snap install bark-monitor</code>.
          </li>
          <li>
            <strong>Pair.</strong> One pairing code links the device to this
            dashboard. Your data syncs automatically.
          </li>
          <li>
            <strong>Proof.</strong> Every event is hash-chained: what you see
            here is exactly what the device measured, and it can be verified.
          </li>
        </ol>
      </section>

      <section className="signin card">
        <h2>Sign in</h2>
        <p>No passwords: you get a one-time sign-in link by email.</p>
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

      <section className="features">
        <div className="card">
          <h3>Tamper-evident by design</h3>
          <p>
            Events are hash-chained on the device and re-verified on arrival:
            no one can quietly rewrite history.
          </p>
        </div>
        <div className="card">
          <h3>Honest numbers</h3>
          <p>
            The detector knows a bark from a meow — and a passing truck. You
            get barking seconds, not noise.
          </p>
        </div>
        <div className="card">
          <h3>GDPR-minimal</h3>
          <p>
            Audio stays home by default. The dashboard only mirrors events,
            and deleting your data deletes everything, for real.
          </p>
        </div>
      </section>

      <p className="fine">
        Already have a sign-in link? Open it from your inbox and you are in.
      </p>
    </div>
  );
}
