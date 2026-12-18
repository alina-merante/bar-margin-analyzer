import { defineConfig } from "@playwright/test";

if (process.env.BMA_TEST_PROFILE !== "integration") {
  throw new Error("Richiede ambiente integration");
}

const viewports = [
  ["desktop", 1440, 1000],
  ["tablet", 1024, 1366],
  ["smartphone", 390, 844],
  ["desktop-portrait", 1000, 1440],
  ["tablet-landscape", 1366, 1024],
  ["smartphone-landscape", 844, 390]
];

export default defineConfig({
  testDir: "../acceptance-tests/automated/camera",
  testMatch: "**/*.spec.mjs",
  workers: 1,
  retries: 0,
  timeout: 120000,
  reporter: "list",
  outputDir: "../.local-backups/integration-ui-test/camera-tests",
  projects: ["chromium", "webkit"].flatMap(browserName =>
    viewports.map(([name, width, height]) => ({
      name: `${browserName}-${name}`,
      use: {
        browserName,
        viewport: { width, height },
        hasTouch: !name.startsWith("desktop"),
        isMobile: name.startsWith("smartphone")
      }
    }))
  ),
  use: {
    baseURL: "http://127.0.0.1:5176",
    headless: true,
    screenshot: "only-on-failure",
    trace: "retain-on-failure"
  }
});
