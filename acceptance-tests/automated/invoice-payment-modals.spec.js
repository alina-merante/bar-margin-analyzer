import { test, expect } from "../../frontend/node_modules/@playwright/test/index.mjs";

// Risoluzioni: le 8 di responsive.spec.js + smartphone in landscape (incluso 280px di altezza).
const viewports = [
  [320, 568],
  [390, 844],
  [430, 932],
  [768, 1024],
  [1024, 768],
  [1280, 800],
  [1440, 900],
  [1920, 1080],
  [568, 320],
  [568, 280],
  [667, 375],
  [844, 390],
];

const MONTH = new Date().toISOString().slice(0, 7);

const ACTION_TIMEOUT = 10000;

test.use({ actionTimeout: ACTION_TIMEOUT });

function logResolution(name, width, height, phase) {
  console.log(`[AT-PAY] ${name} ${width}x${height}: ${phase}`);
}

// Contratti verificati nel backend (backend/app/routers/finance.py):
// GET /api/invoices/{id}/payments
//   { invoice_id, invoice_total, linked_amount, remaining_amount,
//     payments: [{ link_id, payment_id, date, amount, method, counterparty,
//                  reference, transaction_id, source }] }
// GET /api/invoices/{id}/transaction-candidates
//   { invoice_id, linked_amount, remaining_amount,
//     candidates: [{ id, date, description, amount, payment_amount,
//                    counterparty, category_id, confidence }] }
//   confidence: "reliable" | "possible" | "manual_review"
// Le scritture (POST reconcile-transaction, DELETE payments/{link_id})
// vengono sempre intercettate e annullate: nessuna chiamata reale.

const euro = (value) =>
  new Intl.NumberFormat("it-IT", { style: "currency", currency: "EUR" }).format(value);

const round2 = (value) => Math.round(value * 100) / 100;

function buildInvoice(overrides = {}) {
  return {
    id: 999101,
    supplier: "Forniture alimentari e prodotti professionali per la ristorazione",
    invoice_number: "FT-2026-000012345678",
    invoice_date: `${MONTH}-01`,
    date: `${MONTH}-01`,
    due_date: `${MONTH}-28`,
    total: 12345.67,
    linked_amount: 4500.5,
    remaining_amount: 7845.17,
    status: "pending",
    category: "Alimentari",
    file_url: null,
    ...overrides,
  };
}

function buildPayment(n, overrides = {}) {
  return {
    link_id: 7100 + n,
    payment_id: 8100 + n,
    date: `${MONTH}-0${n}`,
    amount: 1000,
    method: "bank_transfer",
    counterparty: `Fornitore movimento ${n}`,
    reference: `RIF-${n}`,
    transaction_id: 9100 + n,
    source: "bank",
    ...overrides,
  };
}

function buildPaymentsResponse(invoice, payments) {
  const linked = round2(payments.reduce((sum, item) => sum + item.amount, 0));
  return {
    invoice_id: invoice.id,
    invoice_total: invoice.total,
    linked_amount: linked,
    remaining_amount: Math.max(0, round2(invoice.total - linked)),
    payments,
  };
}

function buildCandidate(n, overrides = {}) {
  const amount = overrides.payment_amount ?? 1000;
  return {
    id: 9300 + n,
    date: `${MONTH}-${String(n + 9).padStart(2, "0")}`,
    description: `Bonifico sintetico ${n}`,
    amount: -amount,
    payment_amount: amount,
    counterparty: `Controparte ${n}`,
    category_id: null,
    confidence: "manual_review",
    ...overrides,
  };
}

function buildCandidatesResponse(invoice, candidates) {
  return {
    invoice_id: invoice.id,
    linked_amount: invoice.linked_amount,
    remaining_amount: invoice.remaining_amount,
    candidates,
  };
}

function defaultState() {
  const invoice = buildInvoice();
  return {
    invoice,
    invoices: [invoice],
    payments: buildPaymentsResponse(invoice, [
      buildPayment(1, { amount: 3000 }),
      buildPayment(2, { amount: 1500.5, source: "manual", transaction_id: null, method: "cash" }),
    ]),
    candidates: buildCandidatesResponse(invoice, [
      buildCandidate(1, {
        confidence: "reliable",
        counterparty: invoice.supplier,
        payment_amount: 7845.17,
        description: "Bonifico fattura sintetico",
      }),
      buildCandidate(2, {
        confidence: "possible",
        counterparty: "Controparte parziale",
        payment_amount: 2000,
      }),
      buildCandidate(3, {
        confidence: "manual_review",
        counterparty: "Movimento incerto",
        payment_amount: 500,
      }),
    ]),
  };
}

async function mockApi(page, state) {
  const writes = [];

  await page.route("**/api/invoices", (route) => {
    if (route.request().method() !== "GET") {
      writes.push(`${route.request().method()} /api/invoices`);
      return route.abort();
    }
    return route.fulfill({ json: state.invoices });
  });

  await page.route(/\/api\/invoices\/\d+\/payments$/, (route) => {
    if (route.request().method() !== "GET") {
      writes.push(`${route.request().method()} payments`);
      return route.abort();
    }
    return route.fulfill({ json: state.payments });
  });

  await page.route(/\/api\/invoices\/\d+\/transaction-candidates$/, (route) => {
    if (route.request().method() !== "GET") {
      writes.push(`${route.request().method()} transaction-candidates`);
      return route.abort();
    }
    return route.fulfill({ json: state.candidates });
  });

  await page.route(/\/api\/invoices\/\d+\/reconcile-transaction$/, (route) => {
    writes.push(`${route.request().method()} reconcile-transaction`);
    return route.abort();
  });

  await page.route(/\/api\/invoices\/\d+\/payments\/\d+$/, (route) => {
    writes.push(`${route.request().method()} payments/link`);
    return route.abort();
  });

  return writes;
}

async function login(page) {
  await page.goto("/");
  await page.getByLabel("Email").fill(process.env.BMA_TEST_EMAIL);
  await page.getByLabel("Password").fill(process.env.BMA_TEST_PASSWORD);
  await page.getByRole("button", { name: "Accedi", exact: true }).click();

  const selection = page.getByRole("heading", { name: "Seleziona un bar" });

  await expect(selection.or(page.locator("#active-bar"))).toBeVisible();

  if (await selection.isVisible()) {
    await page.getByRole("button", {
      name: process.env.BMA_TEST_BAR,
      exact: true,
    }).click();
  }

  await expect(page).toHaveURL(/\/dashboard$/);
}

async function openPayments(page, invoice) {
  await page.goto("/invoices");

  const row = page.locator(".invoice-clean-table-row")
    .filter({ hasText: invoice.supplier })
    .first();

  await expect(row).toBeVisible();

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

async function openAssociation(page, paymentsDialog) {
  await paymentsDialog
    .getByRole("button", { name: "+ Associa un pagamento", exact: true })
    .click();

  const dialog = page.getByRole("dialog", { name: "Associa pagamento" });

  await expect(dialog).toBeVisible();
  return dialog;
}

// Verifica dimensioni, centratura, raggiungibilita' tramite scroll,
// assenza di overflow orizzontale e di pulsanti tagliati.
async function checkDialog(dialog, label) {
  await expect(dialog, label).toBeVisible();

  const metrics = await dialog.evaluate((el) => {
    const r = el.getBoundingClientRect();
    const vw = document.documentElement.clientWidth;
    const vh = window.innerHeight;
    const backdrop = el.closest(".invoice-reconciliation-backdrop") || el.parentElement;

    const chain = [];
    for (let node = el; node; node = node.parentElement) {
      chain.push(node);
      if (node === backdrop) break;
    }

    const canScrollY = chain.some((node) => {
      const overflowY = getComputedStyle(node).overflowY;
      return (overflowY === "auto" || overflowY === "scroll") &&
        node.scrollHeight > node.clientHeight + 2;
    });

    return {
      width: r.width,
      vw,
      vh,
      left: r.left,
      right: r.right,
      top: r.top,
      bottom: r.bottom,
      centerOffset: Math.abs((r.left + r.right) / 2 - vw / 2),
      fitsWidth: r.left >= -2 && r.right <= vw + 2,
      fitsHeight: r.top >= -2 && r.bottom <= vh + 2,
      canScrollY,
      internalOverflowX: el.scrollWidth > el.clientWidth + 2,
    };
  });

  expect.soft(metrics.fitsWidth, `${label}: dentro la larghezza`).toBe(true);
  expect.soft(metrics.centerOffset, `${label}: modale centrata`).toBeLessThanOrEqual(4);
  expect.soft(metrics.width, `${label}: dimensione minima`).toBeGreaterThanOrEqual(
    Math.min(280, metrics.vw - 16)
  );
  expect.soft(
    metrics.fitsHeight || metrics.canScrollY,
    `${label}: altezza raggiungibile (anche con scroll)`
  ).toBe(true);
  expect.soft(metrics.internalOverflowX, `${label}: nessun overflow interno`).toBe(false);

  const dialogBox = await dialog.boundingBox();
  const buttons = dialog.locator("button:visible");
  const buttonCount = await buttons.count();

  for (let i = 0; i < buttonCount; i++) {
    const box = await buttons.nth(i).boundingBox();
    if (!box || !dialogBox) continue;
    const inside = box.x >= dialogBox.x - 2 &&
      box.x + box.width <= dialogBox.x + dialogBox.width + 2;
    expect.soft(inside, `${label}: pulsante ${i} non tagliato`).toBe(true);
  }

  if (buttonCount > 0) {
    const last = buttons.last();
    await last.scrollIntoViewIfNeeded();
    const reachable = await last.evaluate((el) => {
      const r = el.getBoundingClientRect();
      return r.top >= -2 && r.bottom <= window.innerHeight + 2;
    });
    expect.soft(reachable, `${label}: ultimo pulsante raggiungibile`).toBe(true);
  }
}

// Simmetria: distanza dei riepiloghi dai bordi sinistro e destro della modale.
async function checkSymmetry(dialog, label) {
  const gaps = await dialog.evaluate((el) => {
    if (el.scrollHeight > el.clientHeight + 2) return null;
    const summary = el.querySelector(".invoice-reconciliation-summary");
    if (!summary) return null;
    const d = el.getBoundingClientRect();
    const s = summary.getBoundingClientRect();
    return { left: s.left - d.left, right: d.right - s.right };
  });

  if (gaps) {
    expect.soft(Math.abs(gaps.left - gaps.right), `${label}: simmetria`).toBeLessThanOrEqual(2);
  }
}

async function checkNoClipping(dialog, selector, label) {
  const offenders = await dialog.locator(selector).evaluateAll((nodes) =>
    nodes
      .filter((node) => node.scrollWidth > node.clientWidth + 2)
      .map((node) => node.className || node.tagName)
  );
  expect.soft(offenders, `${label}: testo senza overflow`).toEqual([]);
}

const TEXT_SELECTOR =
  ".invoice-reconciliation-candidate-main, .invoice-reconciliation-candidate-main p, " +
  ".invoice-reconciliation-candidate-main strong, .invoice-reconciliation-candidate-meta";

for (const [width, height] of viewports) {
  test(`AT-PAY: modali Pagamenti e Associa pagamento a ${width}x${height}`, async ({ page }) => {
    test.setTimeout(120000);

    const state = defaultState();
    const writes = await mockApi(page, state);
    await login(page);
    await page.setViewportSize({ width, height });
    logResolution("modali", width, height, "inizio");

    const pay = await openPayments(page, state.invoice);
    await checkDialog(pay, `${width}x${height} pagamenti`);
    await checkSymmetry(pay, `${width}x${height} pagamenti`);
    await expect(pay.locator(".invoice-payment-row")).toHaveCount(2);

    await pay.getByRole("button", { name: "Rimuovi associazione" }).first().click();
    const unlinkConfirm = pay.locator(".invoice-unlink-confirm");
    await expect(unlinkConfirm).toBeVisible();
    await checkDialog(pay, `${width}x${height} conferma scollegamento`);
    await unlinkConfirm.getByRole("button", { name: "Annulla", exact: true }).click();
    await expect(unlinkConfirm).toHaveCount(0);
    await expect(pay.locator(".invoice-payment-row")).toHaveCount(2);
    logResolution("modali", width, height, "pagamenti verificati");

    const assoc = await openAssociation(page, pay);
    await checkDialog(assoc, `${width}x${height} associazione`);
    await checkSymmetry(assoc, `${width}x${height} associazione`);
    await expect(assoc.locator(".invoice-reconciliation-candidate")).toHaveCount(3);

    await assoc
      .locator(".invoice-reconciliation-candidate")
      .first()
      .getByRole("button", { name: "Associa", exact: true })
      .click();

    const assocConfirm = assoc.locator(".invoice-reconciliation-confirm");
    await expect(assocConfirm).toBeVisible();
    await checkDialog(assoc, `${width}x${height} conferma abbinamento`);
    await assocConfirm.getByRole("button", { name: "Annulla", exact: true }).click();
    await expect(assocConfirm).toHaveCount(0);
    logResolution("modali", width, height, "associazione verificata");

    await assoc.getByRole("button", { name: "← Torna ai pagamenti" }).click();
    await expect(pay).toBeVisible();

    await pay.getByRole("button", { name: "Chiudi", exact: true }).click();
    await expect(pay).toHaveCount(0);
    logResolution("modali", width, height, "completato");

    expect(writes).toEqual([]);
  });
}

function buildLongTextState() {
  const longSupplier =
    "Consorzio Distribuzione Bevande Premium Internazionale Settentrionale Spa " +
    "Filiale Operativa Metropolitana Nord Sede Amministrativa Centrale";
  const longCounterparty =
    "BONIFICO A FAVORE DI CONSORZIO DISTRIBUZIONE BEVANDE PREMIUM INTERNAZIONALE " +
    "SETTENTRIONALE SPA FILIALE OPERATIVA METROPOLITANA NORD";
  const longDescription =
    "CAUSALE SINTETICA FATTURA RIFERIMENTO ORDINE MULTIPLO PAGAMENTO PARZIALE " +
    "CODICEPAGAMENTOSINTETICOSENZASPAZI".repeat(2);

  const state = defaultState();
  state.invoice = buildInvoice({
    supplier: longSupplier,
    total: 98765.43,
    linked_amount: 50000,
    remaining_amount: 48765.43,
  });
  state.invoices = [state.invoice];
  state.payments = buildPaymentsResponse(state.invoice, [
    buildPayment(1, { amount: 50000, counterparty: longCounterparty, reference: longDescription }),
  ]);
  state.candidates = buildCandidatesResponse(state.invoice, [
    buildCandidate(1, {
      confidence: "possible",
      counterparty: longCounterparty,
      description: longDescription,
      payment_amount: 20000,
    }),
  ]);
  return state;
}

for (const [width, height] of [[320, 568], [568, 280], [1280, 800]]) {
  test(`AT-PAY: testi lunghi, importi elevati e pagamento parziale a ${width}x${height}`, async ({ page }) => {
    test.setTimeout(120000);

    const state = buildLongTextState();
    const writes = await mockApi(page, state);
    await login(page);
    await page.setViewportSize({ width, height });
    logResolution("testi lunghi", width, height, "inizio");

    const pay = await openPayments(page, state.invoice);
    await checkDialog(pay, `${width}x${height} pagamenti lunghi`);

    await expect(pay.locator(".invoice-reconciliation-summary strong")).toHaveText([
      euro(98765.43),
      euro(50000),
      euro(48765.43),
    ]);

    await checkNoClipping(pay, TEXT_SELECTOR, `${width}x${height} pagamenti`);
    logResolution("testi lunghi", width, height, "pagamenti verificati");

    const assoc = await openAssociation(page, pay);
    await checkDialog(assoc, `${width}x${height} candidato lungo`);
    await checkNoClipping(assoc, TEXT_SELECTOR, `${width}x${height} candidato`);

    await assoc
      .locator(".invoice-reconciliation-candidate")
      .first()
      .getByRole("button", { name: "Associa", exact: true })
      .click();

    await expect(assoc.locator(".invoice-confirm-note")).toHaveText(
      "Verrà registrato un pagamento parziale."
    );
    await checkDialog(assoc, `${width}x${height} conferma parziale`);

    await assoc.locator(".invoice-reconciliation-confirm")
      .getByRole("button", { name: "Annulla", exact: true })
      .click();
    logResolution("testi lunghi", width, height, "associazione verificata");

    await assoc.getByRole("button", { name: "← Torna ai pagamenti" }).click();
    await expect(pay).toBeVisible();

    await pay.getByRole("button", { name: "Chiudi", exact: true }).click();
    await expect(pay).toHaveCount(0);
    logResolution("testi lunghi", width, height, "completato");

    expect(writes).toEqual([]);
  });
}

const sixPayments = () =>
  Array.from({ length: 6 }, (_, index) => buildPayment(index + 1, { amount: 500 + index }));

for (const name of ["vuota", "multipla"]) {
  for (const [width, height] of [[320, 568], [568, 280], [1440, 900]]) {
    test(`AT-PAY: lista pagamenti ${name} a ${width}x${height}`, async ({ page }) => {
      test.setTimeout(120000);

      const state = defaultState();
      const writes = await mockApi(page, state);
      state.payments =
        name === "vuota"
          ? buildPaymentsResponse(state.invoice, [])
          : buildPaymentsResponse(state.invoice, sixPayments());
      await login(page);
      await page.setViewportSize({ width, height });
      logResolution(`lista ${name}`, width, height, "inizio");

      const pay = await openPayments(page, state.invoice);

      if (name === "vuota") {
        await expect(pay.getByText("Nessun pagamento registrato.")).toBeVisible();
        await expect(pay.locator(".invoice-payment-row")).toHaveCount(0);
      } else {
        await expect(pay.locator(".invoice-payment-row")).toHaveCount(6);
      }

      await checkDialog(pay, `${width}x${height} lista ${name}`);

      await pay.getByRole("button", { name: "Chiudi", exact: true }).click();
      await expect(pay).toHaveCount(0);
      logResolution(`lista ${name}`, width, height, "completato");

      expect(writes).toEqual([]);
    });
  }
}

for (const [width, height] of [[320, 568], [568, 280]]) {
  test(`AT-PAY: nessun candidato a ${width}x${height}`, async ({ page }) => {
    test.setTimeout(120000);

    const state = defaultState();
    const writes = await mockApi(page, state);
    state.payments = buildPaymentsResponse(state.invoice, []);
    state.candidates = buildCandidatesResponse(state.invoice, []);
    await login(page);
    await page.setViewportSize({ width, height });
    logResolution("nessun candidato", width, height, "inizio");

    const pay = await openPayments(page, state.invoice);
    const assoc = await openAssociation(page, pay);

    await expect(
      assoc.getByText("Nessun movimento bancario disponibile per questa fattura.")
    ).toBeVisible();
    await checkDialog(assoc, `${width}x${height} nessun candidato`);

    await assoc.getByRole("button", { name: "Chiudi", exact: true }).click();
    await expect(assoc).toHaveCount(0);
    logResolution("nessun candidato", width, height, "completato");

    expect(writes).toEqual([]);
  });
}

test("AT-PAY: badge di affidabilita' e avviso fornitore", async ({ page }) => {
  test.setTimeout(240000);

  const state = defaultState();
  const writes = await mockApi(page, state);
  await login(page);

  await page.setViewportSize({ width: 1280, height: 800 });

  const pay = await openPayments(page, state.invoice);
  const assoc = await openAssociation(page, pay);
  const items = assoc.locator(".invoice-reconciliation-candidate");

  await expect(items).toHaveCount(3);
  await expect(assoc.locator(".invoice-suggested-badge.reliable")).toHaveText("Affidabile");
  await expect(assoc.locator(".invoice-suggested-badge.possible")).toHaveText(
    "Possibile · pagamento parziale"
  );
  await expect(assoc.locator(".invoice-suggested-badge.manual-review")).toHaveText(
    "Da verificare · fornitore non confermato"
  );

  const supplierWarning = assoc.getByText(
    "Il fornitore del movimento potrebbe non coincidere con quello della fattura."
  );

  // Affidabile con fornitore coincidente: nessun avviso.
  await items.nth(0).getByRole("button", { name: "Associa", exact: true }).click();
  await expect(assoc.locator(".invoice-reconciliation-confirm")).toBeVisible();
  await expect(supplierWarning).toHaveCount(0);
  await assoc.locator(".invoice-reconciliation-confirm")
    .getByRole("button", { name: "Annulla", exact: true }).click();

  // Da verificare: avviso visibile.
  await items.nth(2).getByRole("button", { name: "Associa", exact: true }).click();
  await expect(supplierWarning).toBeVisible();
  await checkDialog(assoc, "conferma da verificare");
  await assoc.locator(".invoice-reconciliation-confirm")
    .getByRole("button", { name: "Annulla", exact: true }).click();

  expect(writes).toEqual([]);
});

for (const [width, height] of [[1280, 800], [390, 844]]) {
  test(`AT-PAY: apertura, annullamento e chiusura senza scritture a ${width}x${height}`, async ({ page }) => {
    test.setTimeout(120000);

    const state = defaultState();
    const writes = await mockApi(page, state);
    await login(page);
    await page.setViewportSize({ width, height });
    logResolution("apertura e chiusura", width, height, "inizio");

    const pay = await openPayments(page, state.invoice);

    await pay.getByRole("button", { name: "Rimuovi associazione" }).first().click();
    const unlinkConfirm = pay.locator(".invoice-unlink-confirm");
    await expect(unlinkConfirm).toBeVisible();
    await unlinkConfirm.getByRole("button", { name: "Annulla", exact: true }).click();
    await expect(unlinkConfirm).toHaveCount(0);
    await expect(pay).toBeVisible();
    logResolution("apertura e chiusura", width, height, "annullamento verificato");

    // Percorso 1: X dei Pagamenti chiude solo i Pagamenti.
    await pay.getByRole("button", { name: "Chiudi", exact: true }).click();
    await expect(pay).toHaveCount(0);
    logResolution("apertura e chiusura", width, height, "pagamenti chiusi");

    // Percorso 2: Associa chiude i Pagamenti; la X di Associa chiude entrambe le modali.
    const reopenedForX = await openPayments(page, state.invoice);
    const assocForX = await openAssociation(page, reopenedForX);
    await expect(reopenedForX).toHaveCount(0);
    await assocForX.getByRole("button", { name: "Chiudi", exact: true }).click();
    await expect(assocForX).toHaveCount(0);
    await expect(page.getByRole("dialog", { name: "Pagamenti fattura" })).toHaveCount(0);
    logResolution("apertura e chiusura", width, height, "associazione chiusa con X");

    // Percorso 3: "Torna ai pagamenti" riapre i Pagamenti; poi X dei Pagamenti.
    const reopenedForBack = await openPayments(page, state.invoice);
    const assocForBack = await openAssociation(page, reopenedForBack);
    await assocForBack.getByRole("button", { name: "← Torna ai pagamenti" }).click();
    await expect(assocForBack).toHaveCount(0);
    await expect(reopenedForBack).toBeVisible();
    await reopenedForBack.getByRole("button", { name: "Chiudi", exact: true }).click();
    await expect(reopenedForBack).toHaveCount(0);
    logResolution("apertura e chiusura", width, height, "completato");

    expect(writes).toEqual([]);
  });
}

test("AT-PAY: rotazione con modale aperta", async ({ page }) => {
  test.setTimeout(240000);

  const state = defaultState();
  const writes = await mockApi(page, state);
  await login(page);

  await page.setViewportSize({ width: 390, height: 844 });
  const pay = await openPayments(page, state.invoice);

  // Pagamenti: portrait -> landscape -> portrait.
  await page.setViewportSize({ width: 844, height: 390 });
  await checkDialog(pay, "pagamenti landscape");
  await expect(pay.locator(".invoice-payment-row")).toHaveCount(2);

  await page.setViewportSize({ width: 390, height: 844 });
  await checkDialog(pay, "pagamenti portrait di ritorno");
  await expect(pay.locator(".invoice-payment-row")).toHaveCount(2);

  // Associazione con conferma aperta: rotazione con stato preservato.
  const assoc = await openAssociation(page, pay);
  await assoc.locator(".invoice-reconciliation-candidate").nth(1)
    .getByRole("button", { name: "Associa", exact: true }).click();
  await expect(assoc.locator(".invoice-reconciliation-confirm")).toBeVisible();

  await page.setViewportSize({ width: 568, height: 280 });
  await checkDialog(assoc, "associazione landscape 568x280");
  await expect(assoc.locator(".invoice-reconciliation-confirm")).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  await checkDialog(assoc, "associazione portrait di ritorno");
  await expect(assoc.locator(".invoice-reconciliation-candidate")).toHaveCount(3);

  await assoc.locator(".invoice-reconciliation-confirm")
    .getByRole("button", { name: "Annulla", exact: true }).click();

  expect(writes).toEqual([]);
});
