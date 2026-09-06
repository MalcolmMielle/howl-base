import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The dashboard is served by the FastAPI cloud app at the site root,
// with the API under /auth, /api and /devices. The proxy makes
// `npm run dev` talk to a local backend without CORS setup.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
  server: {
    proxy: {
      // Backend port is one setting: point VITE_API_TARGET at the
      // server you started (default 8000).
      "/auth": process.env.VITE_API_TARGET ?? "http://127.0.0.1:8000",
      "/api": process.env.VITE_API_TARGET ?? "http://127.0.0.1:8000",
      "/devices": process.env.VITE_API_TARGET ?? "http://127.0.0.1:8000",
      // Billing (2c): /billing/me, /billing/checkout, ... — and the
      // simulated checkout page the fake provider serves.
      "/billing": process.env.VITE_API_TARGET ?? "http://127.0.0.1:8000",
      // Device pushes (ingest router) used by the pairing flow.
      "/ingest": process.env.VITE_API_TARGET ?? "http://127.0.0.1:8000",
    },
  },
});
