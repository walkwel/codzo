import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../codzo/static/app",
    emptyOutDir: true,
    chunkSizeWarningLimit: 1400,
  },
  server: { proxy: { "/api": "http://127.0.0.1:8077" } },
});
