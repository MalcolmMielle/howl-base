import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { waitlistSubscribe } from "./api";

/**
 * The waitlist page: a plain email form, open to everyone — no
 * account, no sign-in. This is where "want more?" lands; the address
 * is stored and the operator emails the list when there is news.
 */
export function Waitlist(): ReactNode {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const ack = await waitlistSubscribe(email);
      setDone(ack.message);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not join the waitlist");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="view waitlist-page">
      <div className="view-head">
        <h2>Join the waitlist</h2>
      </div>
      <div className="card waitlist-card">
        <p>
          The hosted cloud is free: a few days of history, one device,
          and your recordings always stay on your own machine.
        </p>
        <p>
          Want more — longer history, more devices, audio uploads,
          evidence reports? Leave your email and we&apos;ll write to you
          when more is available. One email when there is news,
          nothing else.
        </p>
        {done === null ? (
          <form onSubmit={submit}>
            <label htmlFor="waitlist-email">Your email</label>
            <input
              id="waitlist-email"
              type="email"
              required
              value={email}
              onChange={(event): void => setEmail(event.target.value)}
              placeholder="you@example.com"
            />
            <button type="submit" className="primary" disabled={busy}>
              {busy ? "…" : "Join the waitlist"}
            </button>
          </form>
        ) : (
          <p className="ok" role="status">
            {done}
          </p>
        )}
        {error !== null && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <p className="fine">
          Already have the app running? The waitlist is only about the
          hosted cloud — your device keeps working whatever happens.
        </p>
      </div>
    </div>
  );
}
