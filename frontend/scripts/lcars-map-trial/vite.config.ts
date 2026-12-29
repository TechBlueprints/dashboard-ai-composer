import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  root: here("."),
  // Not the dashboard's own cache, which another server may be using
  cacheDir: here("../../node_modules/.vite-map-trial"),
  plugins: [react()],
  server: { port: 5185, strictPort: true, fs: { allow: [here("../..")] } },
  build: { outDir: here("./dist"), emptyOutDir: true, target: "es2021" },
});
