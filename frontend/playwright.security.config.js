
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
  testDir: "../acceptance-tests/automated/document-viewer/security",
  testMatch: "*.spec.mjs",
  workers: 1,
  retries: 0,
  timeout: 30000,
  reporter: "list",
  outputDir: "../acceptance-tests/reports/document-viewer/security",
  use: {
    baseURL: isolatedBaseURL,
    browserName: "chromium",
    headless: true
  }
});
