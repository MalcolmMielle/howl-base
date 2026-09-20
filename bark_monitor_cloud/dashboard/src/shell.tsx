import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { storedToken, storeToken, type Me } from "./api";

export type View =
  | "landing"
  | "verify"
  | "waitlist"
  | "today"
  | "history"
  | "devices"
  | "notifications";
interface ViewLink {
  view: View;
  label: string;
}

const NAV_LINKS: ViewLink[] = [
  { view: "today", label: "Today" },
  { view: "history", label: "History" },
  { view: "devices", label: "Devices" },
  { view: "notifications", label: "Notifications" },
];

const EMAIL_KEY = "bark-cloud-email";

export function currentView(): View {
  // `#/verify?token=…` — strip the query before matching the view, or
  // "verify?token=…" never equals "verify" and the token is ignored.
  const hash = window.location.hash.replace(/^#\/?/, "").split("?")[0];
  switch (hash) {
    case "verify":
    case "waitlist":
    case "today":
    case "history":
    case "devices":
    case "notifications":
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

interface ShellProps {
  auth: AuthState;
  view: View;
  me: Me | null;
  children: ReactNode;
}

export function Shell({ auth, view, me, children }: ShellProps): ReactNode {
  const signedIn = auth.signedIn;
  const navRef = useRef<HTMLDivElement>(null);
  const indicatorRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    // Slide the underline to the active tab. Position is measured from
    // the DOM because tab widths change on any relayout, so a
    // ResizeObserver re-measures on every change.
    const nav = navRef.current;
    const indicator = indicatorRef.current;
    if (nav === null || indicator === null) {
      return;
    }
    const update = (): void => {
      const active = nav.querySelector<HTMLAnchorElement>(".nav-link.active");
      if (active === null) {
        indicator.style.opacity = "0";
        return;
      }
      indicator.style.opacity = "1";
      indicator.style.width = `${active.offsetWidth}px`;
      indicator.style.transform = `translateX(${active.offsetLeft}px)`;
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(nav);
    nav.querySelectorAll(".nav-link").forEach((link) => observer.observe(link));
    return () => observer.disconnect();
  }, [view, signedIn]);
  return (
    <div className="shell">
      <header className="topbar">
        <a
          className="brand"
          href={signedIn ? "#/today" : "#/"}
          aria-label="Howl Base home"
        >
          <span aria-hidden="true">🐕</span> Howl Base
        </a>
        {signedIn ? (
          <nav className="nav" ref={navRef}>
            <span className="nav-indicator" ref={indicatorRef} aria-hidden="true" />
            {NAV_LINKS.map((link) => (
              <a
                key={link.view}
                href={`#/${link.view}`}
                className={view === link.view ? "nav-link active" : "nav-link"}
              >
                {link.label}
              </a>
            ))}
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
      {signedIn && me !== null && me.role === "user" ? (
        // The waitlist door: the free tier's limits, in human words,
        // pointing at the cloud's own waitlist page (or the operator's
        // configured external one).
        <div className="free-tier-banner" role="note">
          <span>
            Free tier: {me.history_days} days of history, one device.{" "}
            {me.waitlist_url.startsWith("http") ? (
              <a href={me.waitlist_url} target="_blank" rel="noreferrer">
                Want more? Join the waitlist.
              </a>
            ) : (
              <a href="#/waitlist">Want more? Join the waitlist.</a>
            )}
          </span>
        </div>
      ) : null}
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
