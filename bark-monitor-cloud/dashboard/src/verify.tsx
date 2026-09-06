import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { verifyMagicLink } from "./api";

interface VerifyProps {
  token: string | null;
  onVerified: (email: string, token: string) => void;
}

export function Verify({ token, onVerified }: VerifyProps): ReactNode {
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (token === null) {
      return;
    }
    verifyMagicLink(token)
      .then((session) => {
        onVerified(session.email, session.token);
      })
      .catch((err: unknown) => {
        setError(err instanceof Error ? err.message : "Verification failed");
      });
  }, [token, onVerified]);

  return (
    <div className="verify card">
      <h2>Signing you in…</h2>
      {token === null ? (
        <>
          <p>This link looks incomplete: no sign-in token found.</p>
          <p>
            Open the link from your email again, or{" "}
            <a href="#/">request a new one</a>.
          </p>
        </>
      ) : error !== null ? (
        <>
          <p className="error" role="alert">
            {error}
          </p>
          <p>
            The link may have expired (they last 30 minutes) or was already
            used. <a href="#/">Request a new one</a>.
          </p>
        </>
      ) : (
        <p className="fine">Verifying your sign-in link…</p>
      )}
    </div>
  );
}
