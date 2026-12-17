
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
import { randomBytes, createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const directory = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(directory, "../../../..");

const python = path.join(root, "backend/.venv/bin/python");
const fixture = path.join(directory, "fixture.py");

const BASE = "/api/bank-imports/drafts";

function fixtureCall(...args) {
  const output = execFileSync(
    python,
    [fixture, ...args.map(String)],
    {
      cwd: root,
      encoding: "utf8",
      timeout: 120000,
    }
  );

  return JSON.parse(output);
}

function snapshot() {
  return fixtureCall("snapshot");
}

function documentState(id) {
  return fixtureCall("document", id);
}

function responseFor(page, pathname, method) {
  return page.waitForResponse(response =>
    new URL(response.url()).pathname === pathname &&
    response.request().method() === method
  );
}

async function login(page) {
  const email = process.env.BMA_BANK_TEST_EMAIL;
  const password = process.env.BMA_BANK_TEST_PASSWORD;

  if (!email || !password) {
    throw new Error("Credenziali ambiente bancario mancanti");
  }

  await page.goto("/");

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);

  await page.getByRole("button", {
    name: "Accedi",
    exact: true,
  }).click();

  const selection = page.getByRole("heading", {
    name: "Seleziona un bar",
  });

  const dashboard = page.locator(
    'nav a[href="/dashboard"]'
  );

  await expect(dashboard.or(selection)).toBeVisible();

  if (await selection.isVisible()) {
    await page.getByRole("button", {
      name: "Bar Demo Bank PDF",
      exact: true,
    }).click();
  }

  await expect(dashboard).toBeVisible();

  await expect(
    page.locator("#active-bar-name")
  ).toHaveText("Bar Demo Bank PDF");

  await expect(
    page.locator('.bar-picker-option[aria-pressed="true"]')
  ).toHaveAttribute("data-bar-id", "1");
}

async function selectJuly(page) {
  const button = page.locator(".month-label-button");

  await expect(button).toBeVisible();

  if (
    (await button.innerText()).trim().toLowerCase()
    !== "luglio 2026"
  ) {
    await button.click();

    await page.locator(".month-picker-month")
      .filter({ hasText: /^Lug$/i })
      .click();
  }

  await expect(button).toHaveText(/luglio 2026/i);
}

async function openHistory(page) {
  await page.goto("/upload");
  await selectJuly(page);

  await expect(page.getByRole("heading", {
    name: testProfile === "integration" ? "Archivio documenti" : "Storico documenti caricati",
  })).toBeVisible();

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
}

function historyRow(page, filename) {
  return page.locator(
    testProfile === "integration"
      ? ".upload-archive-table tbody tr"
      : ".upload-history-table-row"
  )
    .filter({
      has: page.getByText(filename, { exact: true }),
    });
}

async function uploadPdf(page, file) {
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

  const pending = responseFor(page, BASE, "POST");

  await card.locator(
    testProfile === "integration"
      ? "#bank-upload-input"
      : 'input[type="file"]'
  )
    .setInputFiles(file);

  return pending;
}

test("AT-BANK-PDF-SOFT-DELETE-01", async (
  { page, baseURL }, testInfo
) => {
  test.skip(
    baseURL !== isolatedBaseURL,
    "Richiede ambiente bancario isolato"
  );
  expect(baseURL).toBe(isolatedBaseURL);

  const token = randomBytes(6).toString("hex");

  // Verifica database prima di qualsiasi operazione UI.
  const baseline = snapshot();

  const pdf = fixtureCall(
    "generate",
    testInfo.outputPath("fixture"),
    token
  );

  const sourceHash = createHash("sha256")
    .update(readFileSync(pdf.path))
    .digest("hex");

  let original;
  let replacement;
  let imported;

  await test.step("Accesso e selezione ambiente isolato", async () => {
    await login(page);
    await openHistory(page);
  });

  await test.step("Caricamento iniziale", async () => {
    const response = await uploadPdf(page, pdf.path);

    expect(response.status()).toBe(201);

    original = await response.json();

    expect(original.status).toBe("confirmed");

    expect(
      original.confirmation_result.imported_rows
    ).toBe(2);

    await expect(
      historyRow(page, pdf.filename)
    ).toHaveCount(1);

    imported = snapshot();

    const added = imported.filter(
      row => !baseline.some(old => old.id === row.id)
    );

    expect(added).toHaveLength(2);

    expect(added.every(
      row => row.document_id === original.document.id
    )).toBe(true);

    expect(
      added.map(row => row.amount).sort()
    ).toEqual(["-100.00", "250.00"]);

    expect(imported.filter(
      row => baseline.some(old => old.id === row.id)
    )).toEqual(baseline);

    await page.screenshot({
      path: testInfo.outputPath("01-originale-importato.png"),
    });
  });

  await test.step("Cancellazione tramite Storico", async () => {
    const row = historyRow(page, pdf.filename);

    await row.getByTitle(
      testProfile === "integration" ? "Elimina" : "Elimina documento", { exact: true }
    ).click();

    const dialog = page.getByRole("dialog", {
      name: testProfile === "integration" ? "Elimina documento" : "Eliminare il documento?",
    });

    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText(pdf.filename);

    if (testProfile === "integration") {
      await expect(dialog).toContainText(
        "I movimenti bancari già importati saranno conservati."
      );
    }

    const pending = responseFor(
      page,
      `/api/documents/${original.document.id}`,
      "DELETE"
    );

    await dialog.getByRole("button", {
      name: /^Elimina(?: definitivamente)?$/,
    }).click();

    expect((await pending).status()).toBe(200);

    await expect(dialog).toHaveCount(0);
    await expect(row).toHaveCount(0);

    await page.reload();
    await openHistory(page);

    await expect(
      historyRow(page, pdf.filename)
    ).toHaveCount(0);

    expect(snapshot()).toEqual(imported);

    const deleted = documentState(original.document.id);

    expect(deleted.deleted_at).not.toBeNull();
    expect(deleted.deleted_by_user_id).not.toBeNull();
    expect(deleted.draft_status).toBe("confirmed");
    expect(deleted.source_sha256).toBe(sourceHash);

    expect(deleted.document_deleted_at)
      .toBe(deleted.deleted_at);

    await page.screenshot({
      path: testInfo.outputPath("02-documento-eliminato.png"),
    });
  });

  await test.step("Ricaricamento senza duplicazioni", async () => {
    const response = await uploadPdf(page, pdf.path);

    expect(response.status()).toBe(201);

    replacement = await response.json();

    expect(replacement.status).toBe("confirmed");
    expect(replacement.id).not.toBe(original.id);

    expect(replacement.document.id)
      .not.toBe(original.document.id);

    expect(
      replacement.confirmation_result.previously_confirmed
    ).toBe(true);

    expect(
      replacement.confirmation_result.imported_rows
    ).toBe(0);

    await expect(page.getByText(
      "Documento archiviato correttamente. Nessun nuovo movimento importato.",
      { exact: true }
    )).toBeVisible();

    await expect(
      historyRow(page, pdf.filename)
    ).toHaveCount(1);

    expect(snapshot()).toEqual(imported);

    const old = documentState(original.document.id);
    const current = documentState(replacement.document.id);

    expect(old.deleted_at).not.toBeNull();
    expect(current.deleted_at).toBeNull();

    expect(current.stored_filename)
      .not.toBe(old.stored_filename);

    expect(current.source_sha256).toBe(sourceHash);

    expect(
      current.confirmation_result.previous_confirmation_draft_id
    ).toBe(original.id);

    await page.screenshot({
      path: testInfo.outputPath("03-ricaricamento.png"),
    });
  });

  await test.step("Verifica anteprima del nuovo PDF", async () => {
    await historyRow(page, pdf.filename)
      .getByTitle(testProfile === "integration" ? "Visualizza" : "Visualizza documento", { exact: true })
      .click();

    const dialog = page.getByRole("dialog", {
      name: "Documento originale",
    });

    await expect(dialog).toBeVisible();

    const canvas = dialog.locator(
      'canvas[data-render-state="ready"]'
    ).first();

    await expect(canvas).toBeVisible();

    await expect(dialog.getByText(
      testProfile === "integration"
        ? "Caricamento documento..."
        : "Caricamento PDF...", { exact: true }
    )).toHaveCount(0);

    await expect(dialog.getByText(
      "Documento originale non disponibile.",
      { exact: true }
    )).toHaveCount(0);

    await page.screenshot({
      path: testInfo.outputPath("04-anteprima-pdf.png"),
    });

    await dialog.getByRole("button", {
      name: "Chiudi documento",
    }).click();

    await expect(dialog).toHaveCount(0);
  });

  await test.step("Rifiuto duplicato ancora attivo", async () => {
    const response = await uploadPdf(page, pdf.path);

    expect(response.status()).toBe(409);

    await expect(page.getByText(
      "Questo documento è già stato caricato.",
      { exact: true }
    )).toBeVisible();

    await expect(
      historyRow(page, pdf.filename)
    ).toHaveCount(1);

    expect(snapshot()).toEqual(imported);

    await page.screenshot({
      path: testInfo.outputPath("05-duplicato-rifiutato.png"),
    });
  });
});
