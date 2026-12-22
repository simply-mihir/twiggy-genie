import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run dev` gives hot reload and sends API calls to the Python server.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8080" } },
});
