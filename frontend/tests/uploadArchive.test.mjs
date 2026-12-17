import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import {
  filterUploadHistory,
  formatUploadHistoryCount,
  getAvailableUploadCategories,
  getDocumentArchiveStatus,
  getUploadFileAccept,
  getUploadFileFormatError,
  getUploadStatusTone,
  isCashClosureDocument,
  paginateUploadHistory,
} from "../src/uploadArchive.js";

const entries = [
  {
    id: "invoice-1",
    tab: "invoices",
    title: "Caffè Roma",
    detailLabel: "N. FR-001",
    subtitle: "Bevande",
    statusLabel: "Pagata",
    raw: { supplier: "Caffè Roma", invoice_number: "FR-001" },
  },
  {
    id: "cash-1",
    tab: "cash",
    title: "chiusura.pdf",
    subtitle: "Chiusura di cassa",
    statusLabel: "In attesa",
    raw: {},
  },
  {
    id: "bank-1",
    tab: "bank",
    title: "estratto.csv",
    subtitle: "Movimenti bancari",
    statusLabel: "Elaborato",
    raw: {},
  },
];

test("ricerca archivio ignora maiuscole e accenti e trova il numero fattura", () => {
  assert.deepEqual(
    filterUploadHistory(entries, { query: "CAFFE" }).map(({ id }) => id),
    ["invoice-1"]
  );
  assert.deepEqual(
    filterUploadHistory(entries, { query: "fr-001" }).map(({ id }) => id),
    ["invoice-1"]
  );
});

test("categoria e stato si combinano prima della paginazione", () => {
  const filtered = filterUploadHistory(entries, {
    category: "cash",
    status: "In attesa",
  });

  assert.deepEqual(filtered.map(({ id }) => id), ["cash-1"]);
  assert.deepEqual(
    filterUploadHistory(entries, { category: "cash", status: "Elaborato" }),
    []
  );
});

test("paginazione applicata ai risultati filtrati e clamp dopo riduzione", () => {
  const manyEntries = Array.from({ length: 23 }, (_, index) => ({
    id: index + 1,
    tab: index % 2 ? "bank" : "cash",
  }));
  const filteredEntries = filterUploadHistory(manyEntries, { category: "cash" });
  const page = paginateUploadHistory(filteredEntries, 2, 4);

  assert.equal(page.pageCount, 3);
  assert.deepEqual(page.entries.map(({ id }) => id), [9, 11, 13, 15]);

  const reducedPage = paginateUploadHistory(filteredEntries.slice(0, 2), 3, 4);
  assert.equal(reducedPage.currentPage, 1);
  assert.deepEqual(reducedPage.entries.map(({ id }) => id), [1, 3]);
});

test("conteggio archivio usa singolare e plurale", () => {
  assert.equal(formatUploadHistoryCount(1), "1 documento");
  assert.equal(formatUploadHistoryCount(0), "0 documenti");
  assert.equal(formatUploadHistoryCount(2), "2 documenti");
});

test("categorie di caricamento rispettano i permessi e il proprietario", () => {
  assert.deepEqual(
    getAvailableUploadCategories(["invoices.upload"]).map(({ id }) => id),
    ["invoices"]
  );
  assert.deepEqual(
    getAvailableUploadCategories([
      "cash_closures.upload",
      "documents.upload",
    ]).map(({ id }) => id),
    ["bank", "cash-ledger", "other"]
  );
  assert.equal(getAvailableUploadCategories([], true).length, 4);
});

test("gli stati sconosciuti non sono classificati come positivi", () => {
  assert.equal(getUploadStatusTone("Elaborato"), "success");
  assert.equal(getUploadStatusTone("In attesa"), "waiting");
  assert.equal(getUploadStatusTone("Errore"), "error");
  assert.equal(getUploadStatusTone("Stato futuro"), "neutral");
});

test("lo stato archivio usa l'esito cash associato e non deduce quello sconosciuto", () => {
  assert.equal(getDocumentArchiveStatus("Elaborato", "approved"), "Approvata");
  assert.equal(getDocumentArchiveStatus("Elaborato", "annulled"), "Annullata");
  assert.equal(getDocumentArchiveStatus("Elaborato"), "Elaborato");
  assert.equal(getDocumentArchiveStatus("Da verificare"), "Da verificare");
  assert.equal(getDocumentArchiveStatus("Rifiutata"), "Rifiutata");
  assert.equal(getDocumentArchiveStatus("Elaborato", "pending"), "Da verificare");
  assert.equal(getDocumentArchiveStatus("Da verificare", "rejected"), "Rifiutata");
  assert.equal(getDocumentArchiveStatus("future_status"), "Stato non disponibile");

  const statusFiltered = filterUploadHistory([
    { id: 1, tab: "cash", statusLabel: "Approvata" },
    { id: 2, tab: "cash", statusLabel: "Annullata" },
  ], { status: "Approvata" });
  assert.deepEqual(statusFiltered.map(({ id }) => id), [1]);
  assert.equal(getUploadStatusTone("Approvata"), "success");
  assert.equal(getUploadStatusTone("Annullata"), "neutral");
});

test("documenti di chiusura riconoscono sezioni cash e legacy via sezione/stato", () => {
  assert.equal(isCashClosureDocument({ section: "cash" }), true);
  assert.equal(isCashClosureDocument({ section: "cash_closure" }), true);
  assert.equal(isCashClosureDocument({ section: "Chiusure di cassa" }), true);
  assert.equal(isCashClosureDocument({ section: "other" }, "approved"), true);
  assert.equal(isCashClosureDocument({ section: "other", status: "Rifiutata" }), true);
  assert.equal(isCashClosureDocument({ section: "bank", status: "Elaborato" }), false);
});

test("il controllo estensioni rifiuta i formati non ammessi senza cambiare gli allow-list", () => {
  assert.equal(getUploadFileFormatError({ name: "estratto.CSV" }, "bank"), "");
  assert.match(
    getUploadFileFormatError({ name: "estratto.docx" }, "bank"),
    /Formato file non supportato/
  );
  assert.equal(
    getUploadFileAccept("daily-cash"),
    ".csv,.xlsx,.xls,.txt,.pdf,.jpg,.jpeg,.png,.webp"
  );
  assert.equal(
    getUploadFileAccept("invoices"),
    ".pdf,.jpg,.jpeg,.png,.xml,.webp,.heic,.heif"
  );
  assert.equal(getUploadFileAccept("bank"), ".csv,.xlsx,.xls,.pdf");
  assert.equal(getUploadFileAccept("cash-ledger"), ".csv,.xlsx,.xls,.pdf");
  assert.equal(
    getUploadFileAccept("other"),
    ".pdf,.jpg,.jpeg,.png,.csv,.xlsx,.xls,.xml,.txt,.webp"
  );
  assert.match(
    getUploadFileFormatError({ name: "allegato.exe" }, "other"),
    /Formato file non supportato/
  );
});

test("il redesign conserva gli handler di upload e le azioni dell'archivio", async () => {
  const pageSource = await readFile(
    new URL("../src/pages/UploadPage.jsx", import.meta.url),
    "utf8"
  );

  assert.match(pageSource, /handleCashDocument/);
  assert.match(pageSource, /uploadInvoiceAndGoToInvoices/);
  const bankSection = pageSource.split(
    'selectedUploadCategory === "bank" ?'
  )[1].split('selectedUploadCategory === "cash-ledger" ?')[0];

  assert.match(
    bankSection,
    /handleValidatedUpload\(file,\s*"bank",\s*async \(selectedFile\) =>/
  );

  const routingPattern = /if \(\/\\\.pdf\$\/i\.test\(selectedFile\.name\)\) \{\s*const id = await handleBankPdfUpload\(selectedFile\);\s*if \(id != null\) \{\s*navigate\(`\/bank-imports\/review\/\$\{id\}`\);\s*\}\s*\} else \{\s*await handleUpload\(selectedFile,\s*"bank"\);/g;

  assert.equal([...bankSection.matchAll(routingPattern)].length, 2);

  assert.match(pageSource, /canCorrectBankEntry\(entry\)/);
  assert.match(pageSource, /entry\.raw\.bank_import_draft_id/);
  assert.match(pageSource, /handleOtherDocument/);
  assert.match(pageSource, /openHistoryEntry\(entry\)/);
  assert.match(pageSource, /deleteHistoryEntry\(entry\)/);
});

test("la pagina si resetta sui filtri e sul mese, ma non sui normali aggiornamenti dati", async () => {
  const pageSource = await readFile(
    new URL("../src/pages/UploadPage.jsx", import.meta.url),
    "utf8"
  );

  assert.match(
    pageSource,
    /setHistoryPage\(1\);\s*}, \[month, archiveSearch, archiveCategory, archiveStatus\]\);/
  );
  assert.match(
    pageSource,
    /if \(historyPage !== currentHistoryPage\) setHistoryPage\(currentHistoryPage\)/
  );
  assert.doesNotMatch(
    pageSource,
    /setHistoryPage\(1\);\s*}, \[[^\]]*historyEntries/
  );
});

test("il selettore categorie supporta frecce, Home ed End da tastiera", async () => {
  const pageSource = await readFile(
    new URL("../src/pages/UploadPage.jsx", import.meta.url),
    "utf8"
  );

  assert.match(pageSource, /event\.key === "ArrowRight"/);
  assert.match(pageSource, /event\.key === "ArrowLeft"/);
  assert.match(pageSource, /event\.key === "Home"/);
  assert.match(pageSource, /event\.key === "End"/);
});

test("l'archivio correla gli stati cassa via endpoint esistente solo con permesso di lettura", async () => {
  const pageSource = await readFile(
    new URL("../src/pages/UploadPage.jsx", import.meta.url),
    "utf8"
  );

  assert.match(pageSource, /if \(!api \|\| !canViewCashClosures \|\| !month \|\| !cashDocumentKey\)/);
  assert.match(pageSource, /\/api\/cash-closures\/history\?month=/);
  assert.match(pageSource, /String\(item\.document_id\)/);
  assert.match(pageSource, /getDocumentArchiveStatus\(\s*document\.status,\s*closureStatus\s*\)/);
  assert.match(pageSource, /isCashClosureDocument\(document, closureStatus\)/);
});

test("lo storico cassa utilizza il client API del bar attivo", () => {
  const source = readFileSync(
    new URL("../src/pages/UploadPage.jsx", import.meta.url),
    "utf8"
  );

  assert.match(source, /const api = useTenantApi\(\)/);
  assert.match(source, /await api\.fetch\(\s*`\/api\/cash-closures\/history/);
  assert.match(source, /setCashClosureHistorySnapshot\(\{ api, month, history \}\)/);
  assert.match(source, /cashClosureHistorySnapshot\?\.api === api/);
});


test("lo stato bancario Da correggere usa il tono di attesa", async () => {
  const { getUploadStatusTone } = await import("../src/uploadArchive.js");
  assert.equal(getUploadStatusTone("Da correggere"), "waiting");
});
