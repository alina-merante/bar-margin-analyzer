import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "../acceptance-tests/automated/document-viewer/security",
  testMatch: "*.spec.mjs",
  workers: 1,
  retries: 0,
  timeout: 30000,
  reporter: "list",
  outputDir: "../acceptance-tests/reports/document-viewer/security",
  use: {
    baseURL: "http://127.0.0.1:5175",
    browserName: "chromium",
    headless: true
  }
});
