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
      "/auth": "http://127.0.0.1:8000",
      "/api": "http://127.0.0.1:8000",
      "/devices": "http://127.0.0.1:8000",
    },
  },
});
