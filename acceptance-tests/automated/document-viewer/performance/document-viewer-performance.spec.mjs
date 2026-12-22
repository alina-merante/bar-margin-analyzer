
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

import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../../../", import.meta.url));

test("AT-PDF-PERF-01", async ({ page, baseURL }, testInfo) => {
  test.skip(baseURL !== isolatedBaseURL,
    "Richiede ambiente bancario isolato");

  const email = process.env.BMA_BANK_TEST_EMAIL;
  const password = process.env.BMA_BANK_TEST_PASSWORD;
  const fixture = JSON.parse(execFileSync(
    path.join(root, "backend/.venv/bin/python"),
    [
      path.join(root, "acceptance-tests/automated/document-viewer/performance/fixture.py"),
      testInfo.outputPath("fixture"),
      randomBytes(6).toString("hex")
    ],
    {
      cwd: root,
      encoding: "utf8",
      timeout: 120000
    }
  ));

  const filename = fixture.filename;

  expect(email).toBeTruthy();
  expect(password).toBeTruthy();
  expect(filename).toBeTruthy();

  await page.goto("/");
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", {
    name: "Accedi", exact: true
  }).click();

  const dashboard = page.locator('nav a[href="/dashboard"]');
  const selection = page.getByRole("heading", {
    name: "Seleziona un bar"
  });

  await expect.poll(async () =>
    (await dashboard.count()) > 0 ||
    await selection.isVisible()
  ).toBe(true);

  if (await selection.isVisible()) {
    await page.getByRole("button", {
      name: "Bar Demo Bank PDF", exact: true
    }).click();
  }

  await expect(dashboard).toBeAttached();
  await expect(page.locator("#active-bar-name"))
    .toHaveText("Bar Demo Bank PDF");

  await page.goto("/upload");

  const month = page.locator(".month-label-button");
  await expect(month).toBeVisible();

  const monthName = new Intl.DateTimeFormat("it-IT", {
    month: "long"
  }).format(new Date(fixture.year, fixture.month - 1, 1));

  await expect(month).toHaveText(
    new RegExp(`${monthName} ${fixture.year}`, "i")
  );

  let card;

  if (testProfile === "integration") {
    await page.getByRole("tab", {
      name: "Movimenti bancari",
      exact: true,
    }).click();

    card = page.getByRole("tabpanel", {
      name: "Movimenti bancari",
      exact: true,
    });
  } else {
    card = page.locator(".upload-doc-card").filter({
      has: page.getByRole("heading", {
        name: "Movimenti bancari",
        exact: true,
      }),
    });
  }

  const uploadResponse = page.waitForResponse(response =>
    new URL(response.url()).pathname === "/api/bank-imports/drafts" &&
    response.request().method() === "POST"
  );

  await card.locator(
    testProfile === "integration"
      ? "#bank-upload-input"
      : 'input[type="file"]'
  ).setInputFiles(fixture.path);

  const response = await uploadResponse;
  expect(response.status()).toBe(201);

  const imported = await response.json();
  expect(imported.status).toBe("confirmed");

  if (testProfile === "integration") {
    const category = page.getByRole("combobox", {
      name: /^Categoria/,
    });

    if (!(await category.innerText()).includes("Movimenti bancari")) {
      await category.click();
      await page.getByRole("option", {
        name: "Movimenti bancari",
        exact: true,
      }).click();
    }

    await expect(category).toContainText("Movimenti bancari");
  } else {
    await page.getByRole("button", {
      name: "Banca",
      exact: true,
    }).click();
  }

  const row = page.locator(
    testProfile === "integration"
      ? ".upload-archive-table tbody tr"
      : ".upload-history-table-row"
  )
    .filter({ has: page.getByText(filename, { exact: true }) });

  await expect(row).toHaveCount(1);

  const requests = [];
  const metrics = [];


  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (
      request.method() === "GET" &&
      path.startsWith("/api/uploads/documents/") &&
      path.endsWith(".pdf")
    ) {
      requests.push(path);
    }
  });

  const dialog = page.getByRole("dialog", {
    name: "Documento originale"
  });

  for (const phase of ["cold", "warm-1", "warm-2"]) {
    requests.length = 0;

    await page.evaluate(() => {
      window.__pdfPerf = {
        started: null,
        opened: null,
        rendered: null,
        sizes: []
      };

      document.addEventListener("click", () => {
        window.__pdfPerf.started = performance.now();

        function sample() {
          const m = window.__pdfPerf;
          const d = document.querySelector(
            'dialog[aria-label="Documento originale"][open]'
          );

          if (d) {
            if (m.opened === null) {
              m.opened = performance.now();
            }

            const rect = d.getBoundingClientRect();
            m.sizes.push({
              width: rect.width,
              height: rect.height
            });

            if (d.querySelector('canvas[data-render-state="ready"]')) {
              m.rendered = performance.now();
              return;
            }
          }

          if (performance.now() - m.started < 20000) {
            requestAnimationFrame(sample);
          }
        }

        requestAnimationFrame(sample);
      }, { capture: true, once: true });
    });

    await row.getByTitle(testProfile === "integration" ? "Visualizza" : "Visualizza documento", {
      exact: true
    }).click();

    await expect(dialog).toBeVisible();

    await expect(dialog.locator(
      'canvas[data-render-state="ready"]'
    )).toBeVisible({ timeout: 20000 });

    await page.waitForFunction(
      () => window.__pdfPerf.rendered !== null
    );

    const result = await page.evaluate(() => {
      const m = window.__pdfPerf;
      const widths = m.sizes.map(s => s.width);
      const heights = m.sizes.map(s => s.height);

      return {
        openingMs: Math.round(m.opened - m.started),
        renderingMs: Math.round(m.rendered - m.started),
        widthVariationPx: Math.max(...widths) - Math.min(...widths),
        heightVariationPx: Math.max(...heights) - Math.min(...heights)
      };
    });

    metrics.push({
      phase,
      ...result,
      pdfRequests: requests.length
    });

    await dialog.screenshot({
      path: testInfo.outputPath(`${phase}.png`)
    });

    const canvas = dialog.locator("canvas");
    const scroll = dialog.locator(".cash-document-scroll");

    const pagination = dialog.getByRole("navigation", {
      name: "Pagine documento"
    });

    await expect(pagination).toContainText("1 di 3");

    const requestsBeforePagination = requests.length;

    async function changePage(button, number) {
      await pagination.getByRole("button", {
        name: button,
        exact: true
      }).click();

      await expect(pagination).toContainText(`${number} di 3`);

      await expect(dialog.locator(
        `canvas[aria-label="Pagina ${number}"][data-render-state="ready"]`
      )).toBeVisible();
    }

    await changePage("›", 2);
    await changePage("›", 3);
    await changePage("‹", 2);
    await changePage("‹", 1);

    expect.soft(requests.length).toBe(requestsBeforePagination);

    const initialWidth = await canvas.evaluate(
      el => el.getBoundingClientRect().width
    );

    const initialDialog = await dialog.boundingBox();
    const requestsBeforeZoom = requests.length;

    const zoomStarted = performance.now();

    await dialog.getByRole("button", {
      name: "Ingrandisci documento"
    }).click();

    await expect.poll(async () => {
      return canvas.evaluate((el, width) =>
        el.dataset.renderState === "ready" &&
        el.getBoundingClientRect().width >
          width * 1.5,
        initialWidth
      );
    }).toBe(true);

    const zoomMs = Math.round(
      performance.now() - zoomStarted
    );

    const zoomedDialog = await dialog.boundingBox();

    expect.soft(
      Math.abs(zoomedDialog.width - initialDialog.width)
    ).toBeLessThanOrEqual(2);

    expect.soft(
      Math.abs(zoomedDialog.height - initialDialog.height)
    ).toBeLessThanOrEqual(2);

    const scrolling = await scroll.evaluate(el => {
      el.scrollTop = el.scrollHeight;
      el.scrollLeft = el.scrollWidth;

      return {
        vertical: el.scrollTop > 0,
        horizontal: el.scrollLeft > 0
      };
    });

    expect.soft(scrolling.vertical).toBe(true);
    expect.soft(scrolling.horizontal).toBe(true);

    await dialog.getByRole("button", {
      name: "Riduci documento"
    }).click();

    await expect.poll(async () => {
      return canvas.evaluate((el, width) =>
        el.dataset.renderState === "ready" &&
        Math.abs(
          el.getBoundingClientRect().width - width
        ) <= 2,
        initialWidth
      );
    }).toBe(true);

    expect.soft(requests.length).toBe(requestsBeforeZoom);

    const closeStarted = performance.now();

    await dialog.getByRole("button", {
      name: "Chiudi documento"
    }).click();

    await expect(dialog).not.toBeVisible();

    const closingMs = Math.round(
      performance.now() - closeStarted
    );

    Object.assign(metrics[metrics.length - 1], {
      zoomMs,
      closingMs,
      scrolling
    });

    expect.soft(zoomMs).toBeLessThanOrEqual(300);
    expect.soft(closingMs).toBeLessThanOrEqual(150);
  }

  console.log(JSON.stringify(metrics, null, 2));

  await testInfo.attach("pdf-performance", {
    body: JSON.stringify(metrics, null, 2),
    contentType: "application/json"
  });

  for (const result of metrics) {
    const label = result.phase;

    expect.soft(result.openingMs, `${label}: apertura`)
      .toBeLessThanOrEqual(150);

    expect.soft(result.renderingMs, `${label}: rendering`)
      .toBeLessThanOrEqual(
        label === "cold" ? 800 : 400
      );

    expect.soft(result.pdfRequests, `${label}: richieste PDF`)
      .toBe(1);

    expect.soft(result.widthVariationPx, `${label}: larghezza`)
      .toBeLessThanOrEqual(2);

    expect.soft(result.heightVariationPx, `${label}: altezza`)
      .toBeLessThanOrEqual(2);
  }
});
