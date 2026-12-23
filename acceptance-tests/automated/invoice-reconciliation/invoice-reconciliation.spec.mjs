import { test, expect } from "../../../frontend/node_modules/@playwright/test/index.mjs";

import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(directory, "../../..");
const python = path.join(root, "backend/.venv/bin/python");
const fixture = path.join(root, "acceptance-tests/fixtures/invoice_reconciliation_database.py");

const token = randomBytes(6).toString("hex");
const prefix = `AT-RECON-${token}`;
const currentMonth = new Date().toISOString().slice(0, 7);

let ids = null;
let seeded = false;

function fixtureCall(...args) {
  const output = execFileSync(python, [fixture, ...args], {
    cwd: root,
    encoding: "utf8",
    timeout: 120000,
    env: { ...process.env, BMA_TEST_PROFILE: "integration" },
  });
  return JSON.parse(output);
}

function snapshot() {
  return fixtureCall("snapshot", token);
}

function requireEnv(name) {
  const value = process.env[name];
  if (!value) throw new Error(`Variabile ambiente mancante: ${name}`);
  return value;
}

// Chiamata API dal contesto della pagina autenticata, con gli header richiesti dal backend.
async function api(page, method, apiPath, body) {
  const barId = await page
    .locator('.bar-picker-option[aria-pressed="true"]')
    .getAttribute("data-bar-id");

  return page.evaluate(
    async ({ method, apiPath, body, barId }) => {
      const headers = { "X-Expected-Bar-ID": String(barId) };
      if (method !== "GET") {
        const csrf = await (await fetch("/api/auth/csrf", { credentials: "same-origin" })).json();
        headers["X-CSRF-Token"] = csrf.csrf_token;
        headers["Content-Type"] = "application/json";
      }
      const response = await fetch(`/api${apiPath}`, {
        method,
        headers,
        credentials: "same-origin",
        body: body ? JSON.stringify(body) : undefined,
      });
      const text = await response.text();
      return { status: response.status, body: text ? JSON.parse(text) : null };
    },
    { method, apiPath, body, barId },
  );
}

async function payments(page, invoiceKey) {
  const response = await api(page, "GET", `/invoices/${ids.invoices[invoiceKey]}/payments`);
  expect(response.status).toBe(200);
  return response.body;
}

async function login(page) {
  await page.goto("/");
  await page.getByLabel("Email").fill(requireEnv("BMA_TEST_EMAIL"));
  await page.getByLabel("Password").fill(requireEnv("BMA_TEST_PASSWORD"));
  await page.getByRole("button", { name: "Accedi", exact: true }).click();

  const selection = page.getByRole("heading", { name: "Seleziona un bar" });
  const dashboard = page.locator('nav a[href="/dashboard"]');
  await expect(dashboard.or(selection)).toBeVisible();

  if (await selection.isVisible()) {
    await page.getByRole("button", { name: requireEnv("BMA_TEST_BAR"), exact: true }).click();
  }
  await expect(dashboard).toBeVisible();
  await expect(page.locator("#active-bar-name")).toHaveText(requireEnv("BMA_TEST_BAR"));
}

async function openInvoices(page) {
  await page.goto("/invoices");
  await expect(page.locator('input[name="invoice_supplier_search"]')).toBeVisible();
}

async function openPayments(page, invoiceKey) {
  await openInvoices(page);
  await page.locator('input[name="invoice_supplier_search"]').fill(`${prefix} ${invoiceKey}`);
  const row = page.locator(".invoice-clean-table-row").filter({ hasText: `${prefix} ${invoiceKey}` });
  await expect(row).toHaveCount(1);

  // Come nei test grafici: la riga va espansa prima che il pulsante Pagamenti sia visibile.
  const trigger = row.locator(".invoice-unified-payment-btn:visible");
  if ((await trigger.count()) === 0) {
    await row.locator("summary").first().click();
  }
  await expect(trigger.first()).toBeVisible();
  await trigger.first().click();

  const dialog = page.getByRole("dialog", { name: "Pagamenti fattura" });
  await expect(dialog).toBeVisible();
  return dialog;
}

function remainingLocator(dialog) {
  return dialog
    .locator(".invoice-reconciliation-summary > div")
    .filter({ hasText: "Da pagare" })
    .locator("strong");
}

function candidateCard(page, description) {
  return page
    .getByRole("dialog", { name: "Associa pagamento" })
    .locator("article.invoice-reconciliation-candidate")
    .filter({ hasText: description });
}

// Apre "Associa pagamento" e conferma il movimento tramite UI.
async function associateMovement(page, dialog, transactionKey) {
  const description = `${prefix} ${transactionKey} movimento`;
  await dialog.getByRole("button", { name: "+ Associa un pagamento", exact: true }).click();

  const card = candidateCard(page, description);
  await expect(card).toHaveCount(1);
  await card.getByRole("button", { name: "Associa", exact: true }).click();

  const confirm = page.locator(".invoice-reconciliation-confirm");
  await expect(confirm).toBeVisible();

  const [response] = await Promise.all([
    page.waitForResponse(
      r => r.url().includes("/reconcile-transaction") && r.request().method() === "POST",
    ),
    confirm.getByRole("button", { name: "Conferma associazione", exact: true }).click(),
  ]);
  expect(response.status()).toBe(200);

  await expect(page.getByRole("dialog", { name: "Pagamenti fattura" })).toBeVisible();
  await expect(page.getByRole("dialog", { name: "Associa pagamento" })).toHaveCount(0);
}

async function unlinkPayment(page, dialog, transactionKey) {
  const description = `${prefix} ${transactionKey} movimento`;
  const row = dialog.locator(".invoice-payment-row").filter({ hasText: description });
  await expect(row).toHaveCount(1);
  await row.getByRole("button", { name: "Rimuovi associazione", exact: true }).click();

  const confirm = page.locator(".invoice-unlink-confirm");
  await expect(confirm).toBeVisible();
  await confirm.getByRole("button", { name: "Conferma rimozione", exact: true }).click();
  await expect(page.getByText("Pagamento scollegato dalla fattura.")).toBeVisible();
}

test.describe.configure({ mode: "serial" });

test.beforeAll(() => {
  requireEnv("BMA_TEST_EMAIL");
  requireEnv("BMA_TEST_PASSWORD");
  requireEnv("BMA_TEST_BAR");
  ids = fixtureCall("seed", token);
  expect(ids.prefix).toBe(prefix);
  // Il cleanup viene eseguito solo se il seed è stato completato.
  seeded = true;
});

test.afterAll(() => {
  if (seeded) {
    fixtureCall("reset", token);
  }
});

test("1. associa un pagamento totale e chiude la fattura", async ({ page }) => {
  await login(page);
  const dialog = await openPayments(page, "full");
  await associateMovement(page, dialog, "full");

  await expect(remainingLocator(dialog)).toContainText(/0,00/);

  const state = await payments(page, "full");
  expect(Number(state.remaining_amount)).toBe(0);
  expect(state.payments).toHaveLength(1);
  expect(state.payments[0].transaction_id).toBe(ids.transactions.full);
});

test("2. associa un pagamento parziale e mostra il residuo", async ({ page }) => {
  await login(page);
  const dialog = await openPayments(page, "partial");
  const description = `${prefix} partial movimento`;

  await dialog.getByRole("button", { name: "+ Associa un pagamento", exact: true }).click();
  await candidateCard(page, description)
    .getByRole("button", { name: "Associa", exact: true })
    .click();

  const confirm = page.locator(".invoice-reconciliation-confirm");
  await expect(confirm).toContainText("Verrà registrato un pagamento parziale.");
  await confirm.getByRole("button", { name: "Conferma associazione", exact: true }).click();

  await expect(page.getByRole("dialog", { name: "Pagamenti fattura" })).toBeVisible();
  await expect(remainingLocator(dialog)).toContainText(/300,00/);

  const state = await payments(page, "partial");
  expect(Number(state.remaining_amount)).toBe(300);
  expect(state.payments).toHaveLength(1);
});

test("3. associa più movimenti fino al saldo della fattura", async ({ page }) => {
  await login(page);
  const dialog = await openPayments(page, "multi");

  await associateMovement(page, dialog, "multi_1");
  await expect(remainingLocator(dialog)).toContainText(/350,00/);

  await associateMovement(page, dialog, "multi_2");
  await expect(remainingLocator(dialog)).toContainText(/150,00/);

  await associateMovement(page, dialog, "multi_3");
  await expect(remainingLocator(dialog)).toContainText(/0,00/);

  const state = await payments(page, "multi");
  expect(Number(state.remaining_amount)).toBe(0);
  expect(state.payments).toHaveLength(3);
});

test("4. impedisce la doppia associazione dello stesso movimento", async ({ page }) => {
  await login(page);

  const first = await openPayments(page, "double");
  await associateMovement(page, first, "double");

  const second = await openPayments(page, "second");
  await second.getByRole("button", { name: "+ Associa un pagamento", exact: true }).click();
  await expect(candidateCard(page, `${prefix} double movimento`)).toHaveCount(0);
  await page.getByRole("button", { name: "← Torna ai pagamenti", exact: true }).click();

  const response = await api(page, "POST", `/invoices/${ids.invoices.second}/reconcile-transaction`, {
    transaction_id: ids.transactions.double,
  });
  expect(response.status).toBe(409);
  expect(response.body.detail).toMatch(/already used/i);

  const state = await payments(page, "second");
  expect(state.payments).toHaveLength(0);
});

test("5. impedisce pagamenti superiori al residuo", async ({ page }) => {
  await login(page);
  const dialog = await openPayments(page, "over");

  await dialog.getByRole("button", { name: "+ Associa un pagamento", exact: true }).click();
  await expect(candidateCard(page, `${prefix} over movimento`)).toHaveCount(0);
  await page.getByRole("button", { name: "← Torna ai pagamenti", exact: true }).click();

  const response = await api(page, "POST", `/invoices/${ids.invoices.over}/reconcile-transaction`, {
    transaction_id: ids.transactions.over,
  });
  expect(response.status).toBe(409);
  expect(response.body.detail).toMatch(/exceeds invoice remaining/i);

  const state = await payments(page, "over");
  expect(Number(state.remaining_amount)).toBe(300);
  expect(state.payments).toHaveLength(0);
});

test("6. scollega un pagamento e ripristina lo stato della fattura", async ({ page }) => {
  await login(page);
  const dialog = await openPayments(page, "unlink");
  await associateMovement(page, dialog, "unlink");
  await expect(remainingLocator(dialog)).toContainText(/0,00/);

  await unlinkPayment(page, dialog, "unlink");
  await expect(remainingLocator(dialog)).toContainText(/450,00/);

  const state = await payments(page, "unlink");
  expect(Number(state.remaining_amount)).toBe(450);
  expect(state.payments).toHaveLength(0);
});

test("7. mantiene le associazioni dopo il refresh", async ({ page }) => {
  await login(page);
  const dialog = await openPayments(page, "persist");
  await associateMovement(page, dialog, "persist");

  await page.reload();
  const reopened = await openPayments(page, "persist");

  await expect(
    reopened.locator(".invoice-payment-row").filter({ hasText: `${prefix} persist movimento` }),
  ).toHaveCount(1);
  await expect(remainingLocator(reopened)).toContainText(/0,00/);
});

test("8. conserva i movimenti bancari originali dopo lo scollegamento", async ({ page }) => {
  await login(page);
  const before = snapshot().transactions.find(t => t.id === ids.transactions.preserve);
  expect(before).toBeTruthy();

  const dialog = await openPayments(page, "preserve");
  await associateMovement(page, dialog, "preserve");
  await unlinkPayment(page, dialog, "preserve");

  const after = snapshot().transactions.find(t => t.id === ids.transactions.preserve);
  expect(after).toEqual(before);
  expect(after.amount).toBe("-350.00");
});

test("9. aggiorna i KPI senza contabilizzare due volte le uscite", async ({ page }) => {
  await login(page);

  const summaryBefore = (await api(page, "GET", "/analytics/invoices-summary")).body;
  const overviewBefore = (await api(page, "GET", `/analytics/overview?month=${currentMonth}`)).body;

  const dialog = await openPayments(page, "kpi");
  await associateMovement(page, dialog, "kpi");

  const summaryAfter = (await api(page, "GET", "/analytics/invoices-summary")).body;
  const overviewAfter = (await api(page, "GET", `/analytics/overview?month=${currentMonth}`)).body;

  expect(Number(summaryAfter.paid_amount) - Number(summaryBefore.paid_amount)).toBeCloseTo(250, 2);
  expect(Number(summaryBefore.pending_amount) - Number(summaryAfter.pending_amount)).toBeCloseTo(250, 2);
  expect(summaryAfter.total_invoices).toBe(summaryBefore.total_invoices);

  const expensesDelta =
    Number(overviewAfter.pnl_summary.expenses) - Number(overviewBefore.pnl_summary.expenses);
  expect(expensesDelta).toBeCloseTo(250, 2);
});
