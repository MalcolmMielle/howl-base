import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { storedToken, storeToken, type Me } from "./api";

export type View =
  | "landing"
  | "verify"
  | "today"
  | "history"
  | "devices"
  | "notifications"
  | "billing";
interface ViewLink {
  view: View;
  label: string;
}

const NAV_LINKS: ViewLink[] = [
  { view: "today", label: "Today" },
  { view: "history", label: "History" },
  { view: "devices", label: "Devices" },
  { view: "notifications", label: "Notifications" },
  { view: "billing", label: "Subscription" },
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
    case "notifications":
    case "billing":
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
    // the DOM because tab widths change (e.g. "Subscription • Pro" once
    // the tier loads), so a ResizeObserver re-measures on any relayout.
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
          aria-label="Bark monitor home"
        >
          <span aria-hidden="true">🐕</span> Bark monitor
        </a>
        {signedIn ? (
          <nav className="nav" ref={navRef}>
            <span className="nav-indicator" ref={indicatorRef} aria-hidden="true" />
            {NAV_LINKS.map((link) => {
              const label =
                link.view === "billing" && me
                  ? `${link.label} • ${me.tier === "pro" ? "Pro" : "Free"}`
                  : link.label;
              return (
                <a
                  key={link.view}
                  href={`#/${link.view}`}
                  className={view === link.view ? "nav-link active" : "nav-link"}
                >
                  {label}
                </a>
              );
            })}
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
