import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

declare const process: { env: Record<string, string | undefined> };
const api = process.env.IAKARE_API_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: { "/api": api, "/runtime": api, "/health": api, "/auth": api },
  },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
