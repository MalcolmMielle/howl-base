import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";
import { me as fetchMe, listDevices, storedToken, type DeviceOut, type Me } from "./api";
import { Landing } from "./landing";
import { Verify } from "./verify";
import { Today } from "./today";
import { History } from "./history";
import { Devices } from "./devices";
import { Notifications } from "./notifications";
import { Billing } from "./billing";
import { currentView, navigate, Shell, useAuth, type View } from "./shell";

function tokenFromHash(): string | null {
  // The magic link lands on /#/verify?token=... (same origin, no
  // server round-trip); extract the token from the hash.
  const hash = window.location.hash;
  const match = /[?&]token=([^&]+)/.exec(hash);
  return match === null ? null : decodeURIComponent(match[1]);
}

function Dashboard(): ReactNode {
  const auth = useAuth();
  const [view, setView] = useState<View>(currentView());
  const [devices, setDevices] = useState<DeviceOut[] | null>(null);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => {
    const onHash = (): void => setView(currentView());
    window.addEventListener("hashchange", onHash);
    return (): void => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    if (!auth.signedIn || view === "verify" || view === "landing") {
      return;
    }
    listDevices()
      .then((list: DeviceOut[]) => {
        setDevices(list);
        setSelectedIds((prev) => {
          const kept = prev.filter((id) => list.some((d) => d.id === id));
          return kept.length > 0 ? kept : list.map((d) => d.id);
        });
      })
      .catch(() => {
        // 401: session expired — drop it and show the landing page.
        auth.signOut();
      });
    // auth.signedIn changes identity every render of useAuth; depends
    // on the token presence only.
  }, [auth.signedIn, view]);

  // Tier (pro/free) badge: reflect the account's current plan. The
  // effect re-runs on sign-in or view change, e.g. returning from the
  // checkout flow, so the badge updates without a full reload.
  useEffect(() => {
    if (!auth.signedIn || view === "verify" || view === "landing") {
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
  }, [auth.signedIn, view]);

  // Re-read the tier on demand (after a cancel or upgrade) instead of
  // waiting for the next view change.
  const refreshTier = useCallback((): void => {
    fetchMe()
      .then((body: Me): void => setMe(body))
      .catch(() => undefined);
  }, []);

  const refreshDevices = (): void => {
    listDevices()
      .then((list: DeviceOut[]) => {
        setDevices(list);
        setSelectedIds((prev) => {
          const kept = prev.filter((id) => list.some((d) => d.id === id));
          return kept.length > 0 ? kept : list.map((d) => d.id);
        });
      })
      .catch(() => undefined);
  };

  const renderView = (): ReactNode => {
    if (view === "verify") {
      // Whether or not a session exists, an explicit verify hash wins:
      // the token is single-use and belongs to this visit.
      return <Verify token={tokenFromHash()} onVerified={auth.onVerified} />;
    }
    if (!auth.signedIn) {
      return <Landing />;
    }
    switch (view) {
      case "history":
        return (
          <History
            devices={devices}
            selectedIds={selectedIds}
            onChange={setSelectedIds}
          />
        );
      case "devices":
        return (
          <Devices
            devices={devices ?? []}
            onChanged={refreshDevices}
            selectedIds={selectedIds}
            onCreated={(id: number): void => {
              setSelectedIds((prev) =>
                prev.includes(id) ? prev : [...prev, id]
              );
          }}
          />
        );
      case "notifications":
        return (
          <Notifications
            devices={devices ?? []}
            onDevicesChanged={refreshDevices}
          />
        );
      case "billing":
        return <Billing onRefreshTier={refreshTier} />;
      default:
        return (
          <Today
            devices={devices}
            selectedIds={selectedIds}
            onChange={setSelectedIds}
            onDevicesChanged={refreshDevices}
            onDeviceCreated={(id: number): void => {
              setSelectedIds((prev) =>
                prev.includes(id) ? prev : [...prev, id]
              );
            }}
          />
        );
    }
  };

  return (
    <Shell auth={auth} view={view} me={me}>
      {renderView()}
    </Shell>
  );
}

const container = document.getElementById("root");
if (container === null) {
  throw new Error("#root missing in index.html");
}

// Sessions survive a PWA update only if restored eagerly at boot —
// but never rewrite a hash that still carries a token: the magic
// link lands on `/#/verify?token=…` and navigate() would destroy it.
if (storedToken() !== null && window.location.hash.indexOf("?") === -1) {
  navigate(currentView());
}

// PWA: register the service worker (app-shell cache, no analytics).
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js");
}
createRoot(container).render(<Dashboard />);
