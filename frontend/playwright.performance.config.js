
const testProfile = process.env.BMA_TEST_PROFILE ?? "bank";
const isolatedUrls = {
  bank: "http://127.0.0.1:5175",
  integration: "http://127.0.0.1:5176",
};
if (!Object.hasOwn(isolatedUrls, testProfile)) {
  throw new Error("Profilo acceptance non consentito");
}
const isolatedBaseURL = isolatedUrls[testProfile];

import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "../acceptance-tests/automated/document-viewer",
  testMatch: "**/performance/*.spec.mjs",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 120000,
  expect: {
    timeout: 20000
  },
  reporter: [
    ["list"],
    ["html", {
      outputFolder: "../acceptance-tests/reports/document-viewer/performance/html",
      open: "never"
    }],
    ["json", {
      outputFile: "../acceptance-tests/reports/document-viewer/performance/results.json"
    }]
  ],
  outputDir: "../acceptance-tests/reports/document-viewer/performance/artifacts",
  projects: [
    {
      name: "desktop",
      use: {
        viewport: { width: 1440, height: 1000 }
      }
    },
    {
      name: "tablet",
      use: {
        viewport: { width: 1024, height: 1366 },
        hasTouch: true,
        deviceScaleFactor: 2
      }
    },
    {
      name: "smartphone",
      use: {
        viewport: { width: 390, height: 844 },
        hasTouch: true,
        isMobile: true,
        deviceScaleFactor: 3
      }
    }
  ],
  use: {
    baseURL: isolatedBaseURL,
    browserName: "chromium",
    headless: true,
    viewport: {
      width: 1440,
      height: 1000
    },
    screenshot: "only-on-failure"
  }
});
