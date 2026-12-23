import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// `npm run dev` gives hot reload and sends API calls to the Python server.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8080" } },
  test: { environment: "jsdom", globals: true, setupFiles: "src/test-setup.ts", unstubGlobals: true },
});
