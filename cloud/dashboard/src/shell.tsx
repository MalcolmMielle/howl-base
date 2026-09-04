import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { me as fetchMe, storedToken, storeToken, type Me } from "./api";

export type View = "landing" | "verify" | "today" | "history" | "devices";

interface ViewLink {
  view: View;
  label: string;
}

const NAV_LINKS: ViewLink[] = [
  { view: "today", label: "Today" },
  { view: "history", label: "History" },
  { view: "devices", label: "Devices" },
];

const EMAIL_KEY = "bark-cloud-email";

export function currentView(): View {
  // `#/verify?token=…` — strip the query before matching the view, or
  // "verify?token=…" never equals "verify" and the token is ignored.
  const hash = window.location.hash.replace(/^#\/?/, "").split("?")[0];
  switch (hash) {
    case "verify":
    case "today":
    case "history":
    case "devices":
      return hash;
    default:
      return storedToken() === null ? "landing" : "today";
  }
}

export function navigate(view: View): void {
  window.location.hash = `/${view}`;
}

export interface AuthState {
  signedIn: boolean;
  email: string | null;
  signOut: () => void;
  onVerified: (email: string, token: string) => void;
}

export function useAuth(): AuthState {
  // Read storage synchronously at first render: a stored session must
  // not flash the landing page before an effect runs.
  const [email, setEmail] = useState<string | null>(() => {
    if (storedToken() === null) {
      return null;
    }
    return window.localStorage.getItem(EMAIL_KEY);
  });

  useEffect(() => {
    const onStorage = (): void => {
      if (storedToken() === null) {
        setEmail(null);
      } else {
        setEmail(window.localStorage.getItem(EMAIL_KEY));
      }
    };
    window.addEventListener("storage", onStorage);
    return (): void => window.removeEventListener("storage", onStorage);
  }, []);

  const signOut = useCallback((): void => {
    storeToken(null);
    window.localStorage.removeItem(EMAIL_KEY);
    setEmail(null);
    navigate("landing");
  }, []);

  const onVerified = useCallback((verifiedEmail: string, token: string): void => {
    storeToken(token);
    window.localStorage.setItem(EMAIL_KEY, verifiedEmail);
    setEmail(verifiedEmail);
    navigate("today");
  }, []);

  return { signedIn: email !== null, email, signOut, onVerified };
}

/** The signed-in user's tier, for the header badge and gating hints.
 *
 * Null while loading (or signed out): the badge stays hidden rather
 * than flashing "free" at a pro user.
 */
export function useTier(): Me | null {
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => {
    if (storedToken() === null) {
      setMe(null);
      return;
    }
    let alive = true;
    fetchMe()
      .then((body: Me): void => {
        if (alive) {
          setMe(body);
        }
      })
      .catch(() => undefined);
    return (): void => {
      alive = false;
    };
  }, []);

  return me;
}

interface ShellProps {
  auth: AuthState;
  view: View;
  children: ReactNode;
}

export function Shell({ auth, view, children }: ShellProps): ReactNode {
  const signedIn = auth.signedIn;
  const me = useTier();
  return (
    <div className="shell">
      <header className="topbar">
        <a
          className="brand"
          href={signedIn ? "#/today" : "#/"}
          aria-label="Bark monitor home"
        >
          <span aria-hidden="true">🐕</span> Bark monitor
        </a>
        {signedIn ? (
          <nav className="nav">
            {NAV_LINKS.map((link) => (
              <a
                key={link.view}
                href={`#/${link.view}`}
                className={view === link.view ? "nav-link active" : "nav-link"}
              >
                {link.label}
              </a>
            ))}
            {me !== null && (
              <span
                className={me.tier === "pro" ? "badge tier pro" : "badge tier"}
                title={`Plan: ${me.tier} — ${me.max_devices} device(s), ${me.history_days}-day history`}
              >
                {me.tier === "pro" ? "pro" : "free"}
              </span>
            )}
            <button type="button" className="sign-out" onClick={auth.signOut}>
              Sign out
            </button>
          </nav>
        ) : (
          <a className="nav-link" href="#/">
            Sign in
          </a>
        )}
      </header>
      <main className="content">{children}</main>
      <footer className="footer">
        <span>
          Open source (AGPL) ·{" "}
          <a href="https://codeberg.org/MalcolmMielle/bark_monitor">codeberg</a>
        </span>
      </footer>
    </div>
  );
}
