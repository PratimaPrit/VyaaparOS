import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  timeout: 45000,
  globalSetup: "./e2e/start-api.mjs",
  use: {
    baseURL: `http://127.0.0.1:${process.env.E2E_PORT || 8021}`,
    channel: process.env.BROWSER_CHANNEL || "chrome",
    headless: true,
    viewport: { width: 1420, height: 980 },
  },
});
