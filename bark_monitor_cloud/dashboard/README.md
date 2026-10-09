# bark-monitor dashboard

The hosted cloud dashboard: a small React + Vite + TypeScript PWA
served by the FastAPI cloud app at the site root. No UI framework, no
router library, no chart library — the whole bundle is ~76 kB gzipped
(including the hand-drawn SVG art on the landing page), and nothing
loads from third parties (GDPR-minimal).

## Views

- **Landing** — the conversion page: pitch, what-you-need summary
  (Pi 4/5 + USB mic, ~CHF 60, link to the docs hardware guide),
  install options (snap, Docker), pricing,
  magic-link sign-in form.
- **Verify** — consumes a one-time sign-in token (from the emailed
  link) and stores the session JWT in `localStorage`.
- **Today** — barking seconds today, events mirrored, chain integrity
  badge, chain head, recent activity feed.
- **History** — barking-seconds-per-day bar chart (pure SVG) for the
  last 7/14/30 days.
- **Devices** — create a device, show its one-time pairing code (for
  `bark-monitor-cloud-pair`), toggle per-device audio upload consent
  (off by default), delete a device (GDPR erasure, with confirm).

Routing is hash-based (`#/today`, `#/history`, `#/devices`,
`#/verify?token=...`), so the FastAPI side only ever needs to serve
`index.html` plus hashed assets — no SSR, no history-mode fallback
table.

## Develop

Two processes: the API and the Vite dev server.

```bash
# terminal 1 — the backend
python -m bark_monitor_cloud.scripts.serve  # from cloud/, serves 127.0.0.1:8000

# terminal 2 — the dashboard
npm install
npm run dev                            # serves http://localhost:5173
```

Open **http://localhost:5173**. The dev server proxies `/auth`, `/api`
and `/devices` to `http://127.0.0.1:8000`.

**Moving ports:** the frontend follows Vite's own flag —
`npm run dev -- --port 5174`. If the *backend* is not on 8000, tell the
proxy where it is:

```bash
VITE_API_TARGET=http://127.0.0.1:8001 npm run dev
```

**Signing in while developing:** there are no passwords. Submit an email
on the landing page; without SMTP configured the one-time link is
printed to the **backend terminal** (`[magic-link] you@example.com:
http://127.0.0.1:8000/#/verify?token=…`). Paste it into the browser
(swap host/port to 5173 if you like — the token is host-agnostic) and
you are in. Each link works once, expires after 30 minutes, and the
landing page tells you honestly which delivery mode happened. See
[the cloud docs](../docs/cloud.md#running-your-own-server) for the
SMTP and secret-key settings.

**Demo data:** `bark_monitor_cloud/bark_monitor_cloud/scripts/seed_demo_data.py`
fills an account with
three weeks of realistic events (see the cloud docs) so Today, History
and Devices have something to show.

Hard-reload once after redeploying/rebuilding (`Ctrl+Shift+R`): the
service worker caches the app shell, network-first since v2.

## Build

```bash
npm run build
```

Outputs to `dist/`. `create_app()` mounts it automatically when
present: without a build the API serves alone (that is how the test
suite runs) and every non-API path — `/` included — returns
`{"detail":"Not Found"}`. Fresh clones need `npm ci && npm run build`
here before the server has a web UI; see the
[cloud docs](../../docs/cloud.md#running-your-own-server).

## PWA

`public/sw.js` precaches the app shell (`/`, `index.html`, manifest,
icon) so the dashboard opens offline with the last synced build; API
paths are always served from the network. The manifest declares
`display: standalone`, a theme colour matching the site, and SVG
icons (including a maskable variant).
