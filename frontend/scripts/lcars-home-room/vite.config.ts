import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/** The bench (index.html), built by measure.mjs into a folder of its own. */
export default defineConfig({ root: fileURLToPath(new URL(".", import.meta.url)), base: "./", plugins: [react()], build: { target: "es2022", chunkSizeWarningLimit: 4000 } });
