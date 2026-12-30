import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Build lands inside the Python package (the Pulse pattern): installing
// okto-nexus serves the dashboard without Node on the user's machine.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../src/okto_nexus/adapters/inbound/http/static",
    emptyOutDir: true,
    // For an older target, the minifier breaks how xterm answers a harness that asks for a mode.
    target: "es2021",
  },
  server: {
    port: 5202,
    proxy: {
      "/api": {target: "http://127.0.0.1:8202", ws: true},
      "/v1": "http://127.0.0.1:8202",
      "/mcp": "http://127.0.0.1:8202",
    },
  },
});
