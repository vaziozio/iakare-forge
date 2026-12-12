import { defineConfig, devices } from "@playwright/test";

/**
 * Browser end-to-end flow against a running stack (not a dev server started here).
 * Default target: Docker Compose with the local model profile (no API key), see docs/getting-started.md.
 *   IAKARE_E2E_URL=http://127.0.0.1:8080 npx playwright test
 */
export default defineConfig({
  testDir: "e2e",
  timeout: 5 * 60 * 1000, // CPU-only model server in CI
  expect: { timeout: 30 * 1000 },
  retries: 0,
  // The specs share one running stack: on an empty database both would create the default project at once (409).
  workers: 1,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.IAKARE_E2E_URL ?? "http://127.0.0.1:8080",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
