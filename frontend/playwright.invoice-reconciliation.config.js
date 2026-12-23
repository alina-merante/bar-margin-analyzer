const testProfile = process.env.BMA_TEST_PROFILE ?? "bank";
if (testProfile !== "integration") {
  throw new Error("Profilo acceptance non consentito");
}

import { defineConfig } from "@playwright/test";

const reports = "../acceptance-tests/reports/invoice-reconciliation";

export default defineConfig({
  testDir: "../acceptance-tests/automated/invoice-reconciliation",
  testMatch: "**/*.spec.mjs",

  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 120000,

  expect: {
    timeout: 15000,
  },

  reporter: [
    ["list"],
    ["html", {
      outputFolder: `${reports}/playwright-html`,
      open: "never",
    }],
    ["json", {
      outputFile: `${reports}/playwright-results.json`,
    }],
  ],

  outputDir: `${reports}/browser-artifacts`,

  use: {
    baseURL: "http://127.0.0.1:5176",
    browserName: "chromium",
    actionTimeout: 10000,
    headless: true,
    viewport: {
      width: 1440,
      height: 1000,
    },
    screenshot: "only-on-failure",
    trace: "off",
    video: "off",
  },
});
