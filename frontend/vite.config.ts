import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev proxy target: a dashboard server on this computer, or a whole dashboard:
// VITE_API_TARGET=http://my-dashboard.local (its nginx; the server itself
// answers only on its own box, see [server] bind).
const apiTarget = process.env.VITE_API_TARGET || "http://localhost:5099";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "dist",
    // Kiosk hardware (J5005/i3) — keep chunks simple, no module preload games.
    // Not es2020: for that esbuild 0.25 rewrites `let t = a; return t ||= b`
    // into code that names a variable it has dropped, and the map library
    // (lcars/openMap.ts) then fails in the built page only.
    target: "es2021",
  },
  server: {
    proxy: {
      "/api": { target: apiTarget, changeOrigin: true },
    },
  },
});
