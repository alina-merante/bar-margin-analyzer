
const testProfile = process.env.BMA_TEST_PROFILE ?? "bank";
const isolatedUrls = {
  bank: "http://127.0.0.1:5175",
  integration: "http://127.0.0.1:5176",
};
if (!Object.hasOwn(isolatedUrls, testProfile)) {
  throw new Error("Profilo acceptance non consentito");
}
const isolatedBaseURL = isolatedUrls[testProfile];

import { test, expect } from "../../../../frontend/node_modules/@playwright/test/index.mjs";

test("AT-PDF-LIFE-01: PDF errors and viewer lifecycle", async ({
  page,
  baseURL
}) => {
  test.skip(
    baseURL !== isolatedBaseURL,
    "Richiede ambiente Vite isolato"
  );

  const unexpectedErrors = [];

  page.on("pageerror", error => {
    unexpectedErrors.push(error.message);
  });

  await page.route("**/__pdf-viewer-test__", route =>
    route.fulfill({
      contentType: "text/html",
      body: '<html><body><div id="test-root"></div></body></html>'
    })
  );

  await page.goto("/__pdf-viewer-test__");

  await page.evaluate(async () => {
    const runtime = (await import("/@react-refresh")).default;

    runtime.injectIntoGlobalHook(window);
    window.$RefreshReg$ = () => {};
    window.$RefreshSig$ = () => type => type;
    window.__vite_plugin_react_preamble_installed__ = true;

    const harness = await import(
      "/tests/browser/pdfViewerHarness.js"
    );

    await harness.setup();
  });

  const trigger = page.getByRole("button", {
    name: "Visualizza documento",
    exact: true
  });

  const dialog = page.getByRole("dialog", {
    name: "Documento originale"
  });

  const errorMessage = dialog.getByText(
    "Documento originale non disponibile.",
    { exact: true }
  );

  const readyCanvas = dialog.locator(
    'canvas[data-render-state="ready"]'
  );

  let requestIndex = 0;

  async function open() {
    await trigger.click();
    await expect(dialog).toBeVisible();

    await expect.poll(() =>
      page.evaluate(() =>
        window.viewerHarness.requests.length
      )
    ).toBe(requestIndex + 1);
  }

  async function resolve(mode) {
    await page.evaluate(({ index, mode }) => {
      window.viewerHarness.resolve(index, mode);
    }, { index: requestIndex++, mode });
  }

  async function close() {
    await dialog.getByRole("button", {
      name: "Chiudi documento"
    }).click();

    await expect(dialog).not.toBeVisible();
    await expect(trigger).toBeEnabled();
  }

  await test.step("Missing document", async () => {
    await open();
    await resolve("missing");
    await expect(errorMessage).toBeVisible();
    await close();
  });

  await test.step("Invalid PDF", async () => {
    await open();
    await resolve("invalid");
    await expect(errorMessage).toBeVisible();
    await close();
  });

  await test.step("Reopen after errors", async () => {
    await open();
    await resolve("valid");

    await expect(readyCanvas).toBeVisible();
    await expect(errorMessage).toHaveCount(0);

    await close();
  });

  await test.step("Close during pending download", async () => {
    await open();

    await expect(dialog.getByText(
      "Caricamento documento...",
      { exact: true }
    )).toBeVisible();

    await close();

    const before = await page.evaluate(() =>
      window.viewerHarness.created.length
    );

    await resolve("valid");

    await page.evaluate(() =>
      new Promise(resolve => setTimeout(resolve, 150))
    );

    expect(await page.evaluate(() =>
      window.viewerHarness.created.length
    )).toBe(before);

    await expect(dialog).not.toBeVisible();
  });

  await test.step("Rapid pagination and zoom", async () => {
    await open();
    await resolve("valid");

    await expect(readyCanvas).toBeVisible();

    const navigation = dialog.getByRole("navigation", {
      name: "Pagine documento"
    });

    await navigation.getByRole("button", {
      name: "›", exact: true
    }).click();

    await navigation.getByRole("button", {
      name: "›", exact: true
    }).click();

    await navigation.getByRole("button", {
      name: "‹", exact: true
    }).click();

    await dialog.getByRole("button", {
      name: "Ingrandisci documento"
    }).click();

    await dialog.getByRole("button", {
      name: "Riduci documento"
    }).click();

    await expect(navigation).toContainText("2 di 3");

    await expect(dialog.locator(
      'canvas[aria-label="Pagina 2"][data-render-state="ready"]'
    )).toBeVisible();

    await expect(errorMessage).toHaveCount(0);

    await close();
  });

  await test.step("Close during PDF initialization", async () => {
    await open();
    await resolve("valid");

    await expect(dialog.locator("canvas")).toBeAttached();

    await close();

    await expect(dialog.locator("canvas")).toHaveCount(0);
  });

  await test.step("Final reopening", async () => {
    await open();
    await resolve("valid");

    await expect(readyCanvas).toBeVisible();
    await expect(errorMessage).toHaveCount(0);

    await close();
  });

  await expect.poll(() =>
    page.evaluate(() =>
      window.viewerHarness.created.filter(
        url => !window.viewerHarness.revoked.includes(url)
      ).length
    )
  ).toBe(0);

  expect(unexpectedErrors).toEqual([]);
});
