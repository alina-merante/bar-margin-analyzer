import { describe, it } from "node:test";
import assert from "node:assert/strict";

import {
  activeBankRows,
  isIncompleteBankRow,
  bankReviewCounts,
  filterBankRows,
  paginateBankRows,
  formatBankMoney,
  bankBalanceAnomalies,
  bankConfirmationBlockers,
  buildBankConfirmation,
} from "../src/bankImportReview.js";

function fixture() {
  return {
    id: 10,
    version: 3,
    status: "pending",
    extraction_metadata: { requires_ocr: false },
    review_balance_check: {
      status: "ok",
      totals_status: "ok",
      running_balance_status: "ok",
      calculation_complete: true,
      requires_ocr: false,
      running_balance_row_ids: [],
    },
    duplicate_candidates: { 2: 1 },
    rows: [
      {
        id: 1,
        booking_date: "2026-07-10",
        description: "Bonifico Torrefazione Caffe Torino - fattura marzo",
        amount: "-120.50",
        flags: [],
      },
      {
        id: 2,
        booking_date: "2026-07-11",
        description: "Accredito POS Nexi - incassi giornalieri",
        amount: "250.00",
        flags: [{ severity: "review" }],
      },
      {
        id: 3,
        booking_date: "2026-07-12",
        description: "Pagamento Latte Piemonte - fornitura latte",
        amount: "10.00",
        is_deleted: true,
      },
    ],
  };
}

describe("Revisione movimenti bancari", () => {
  it("esclude i movimenti eliminati", () => {
    assert.deepEqual(activeBankRows(fixture()).map(r => r.id), [1, 2]);
  });

  it("calcola correttamente i contatori", () => {
    assert.deepEqual(bankReviewCounts(fixture()), {
      all: 2,
      review: 1,
      duplicates: 1,
      incomplete: 0,
    });
  });

  it("filtra i movimenti da verificare", () => {
    assert.deepEqual(
      filterBankRows(fixture(), "review").map(r => r.id),
      [2]
    );
  });

  it("filtra i duplicati", () => {
    assert.deepEqual(
      filterBankRows(fixture(), "duplicates").map(r => r.id),
      [2]
    );
  });

  it("cerca senza distinzione tra maiuscole e minuscole", () => {
    assert.deepEqual(
      filterBankRows(fixture(), "all", "BONIFICO").map(r => r.id),
      [1]
    );
  });

  it("combina ricerca e filtro", () => {
    assert.equal(
      filterBankRows(fixture(), "duplicates", "bonifico").length,
      0
    );
  });

  it("cerca per data e importo", () => {
    assert.equal(filterBankRows(fixture(), "all", "2026-07-10").length, 1);
    assert.equal(filterBankRows(fixture(), "all", "120,50").length, 1);
  });

  it("segnala le anomalie dei saldi progressivi", () => {
    const draft = fixture();
    draft.review_balance_check.running_balance_row_ids = [1];
    assert.equal(bankReviewCounts(draft).review, 2);
  });

  it("riconosce i campi obbligatori mancanti", () => {
    const row = fixture().rows[0];

    for (const change of [
      { booking_date: null },
      { description: " " },
      { amount: null },
      { amount: undefined },
      { amount: "" },
    ]) {
      assert.equal(isIncompleteBankRow({ ...row, ...change }), true);
    }
  });

  it("accetta un importo pari a zero", () => {
    assert.equal(
      isIncompleteBankRow({ ...fixture().rows[0], amount: 0 }),
      false
    );
  });

  it("pagina 51 movimenti senza perderne nessuno", () => {
    const rows = Array.from({ length: 51 }, (_, id) => ({ id }));

    const pages = [1, 2, 3].map(page => paginateBankRows(rows, page));

    assert.deepEqual(pages.map(p => p.rows.length), [25, 25, 1]);
    assert.deepEqual(pages.flatMap(p => p.rows), rows);
    assert.equal(pages[0].totalPages, 3);
  });

  it("gestisce pagine fuori intervallo", () => {
    assert.equal(paginateBankRows([1, 2], 99).page, 1);
    assert.equal(paginateBankRows([], 0).page, 1);
    assert.equal(paginateBankRows([], 1).totalRows, 0);
  });

  it("formatta gli importi in italiano", () => {
    assert.match(formatBankMoney("1234.56"), /1\.234,56/);
    assert.match(formatBankMoney("-120.50"), /-120,50/);
    assert.match(formatBankMoney(0), /0,00/);
  });

  it("non trasforma importi mancanti in zero", () => {
    for (const value of [null, undefined, "", NaN, Infinity]) {
      assert.equal(formatBankMoney(value), "Non disponibile");
    }
  });
});

describe("Conferma importazione bancaria", () => {
  it("genera il payload corretto", () => {
    assert.deepEqual(
      buildBankConfirmation(fixture(), { acknowledged: true }),
      {
        version: 3,
        review_acknowledged: true,
        balance_override_acknowledged: false,
        balance_override_reason: null,
        force_import_row_ids: [],
        duplicate_candidates_seen: { 2: 1 },
      }
    );
  });

  it("richiede la verifica esplicita dei movimenti", () => {
    assert.throws(
      () => buildBankConfirmation(fixture()),
      /verificato/
    );
  });

  for (const key of [
    "status",
    "totals_status",
    "running_balance_status",
  ]) {
    it(`richiede autorizzazione per anomalia ${key}`, () => {
      const draft = fixture();
      draft.review_balance_check[key] = "mismatch";

      assert.deepEqual(bankBalanceAnomalies(draft), [key]);

      assert.throws(
        () => buildBankConfirmation(draft, { acknowledged: true }),
        /quadratura/
      );
    });
  }

  it("richiede una motivazione non vuota", () => {
    const draft = fixture();
    draft.review_balance_check.status = "mismatch";

    assert.throws(() => buildBankConfirmation(draft, {
      acknowledged: true,
      overrideAcknowledged: true,
      overrideReason: "   ",
    }), /motiv/);
  });

  it("conserva la motivazione dell'anomalia", () => {
    const draft = fixture();
    draft.review_balance_check.status = "mismatch";

    const payload = buildBankConfirmation(draft, {
      acknowledged: true,
      overrideAcknowledged: true,
      overrideReason: " Differenza verificata manualmente ",
    });

    assert.equal(payload.balance_override_acknowledged, true);
    assert.equal(
      payload.balance_override_reason,
      "Differenza verificata manualmente"
    );
  });

  it("rifiuta motivazioni superiori a 1000 caratteri", () => {
    const draft = fixture();
    draft.review_balance_check.status = "mismatch";

    assert.throws(() => buildBankConfirmation(draft, {
      acknowledged: true,
      overrideAcknowledged: true,
      overrideReason: "a".repeat(1001),
    }), /1000/);
  });

  it("mantiene l'anomalia progressiva originale non risolta", () => {
    const draft = fixture();
    draft.review_balance_check.running_balance_status = "not_available";
    draft.review_balance_check.unresolved_original_running_balance = true;

    assert.deepEqual(bankBalanceAnomalies(draft), [
      "unresolved_original_running_balance",
    ]);

    assert.throws(
      () => buildBankConfirmation(draft, { acknowledged: true }),
      /quadratura/
    );
  });

  it("consente la conferma senza saldi disponibili", () => {
    const draft = fixture();

    for (const key of [
      "status", "totals_status", "running_balance_status",
    ]) {
      draft.review_balance_check[key] = "not_available";
    }

    assert.equal(bankConfirmationBlockers(draft).length, 0);
    assert.equal(buildBankConfirmation(draft, {
      acknowledged: true,
    }).balance_override_acknowledged, false);
  });

  it("blocca i movimenti incompleti", () => {
    const draft = fixture();
    draft.rows[0].amount = null;

    assert.throws(
      () => buildBankConfirmation(draft, { acknowledged: true }),
      /obbligatori/
    );
  });

  it("blocca i documenti che richiedono OCR", () => {
    const draft = fixture();
    draft.extraction_metadata.requires_ocr = true;

    assert.throws(
      () => buildBankConfirmation(draft, { acknowledged: true }),
      /OCR/
    );
  });

  it("blocca i controlli incompleti", () => {
    const draft = fixture();
    draft.review_balance_check.calculation_complete = false;

    assert.throws(
      () => buildBankConfirmation(draft, { acknowledged: true }),
      /non sono completi/
    );
  });

  it("blocca la conferma senza controllo duplicati aggiornato", () => {
    const draft = fixture();
    delete draft.duplicate_candidates;

    assert.throws(
      () => buildBankConfirmation(draft, { acknowledged: true }),
      /duplicati/
    );
  });

  it("consente un controllo duplicati vuoto", () => {
    const draft = fixture();
    draft.duplicate_candidates = {};

    assert.equal(bankConfirmationBlockers(draft).length, 0);
  });

  it("consente l'importazione esplicita di un duplicato", () => {
    const payload = buildBankConfirmation(fixture(), {
      acknowledged: true,
      forcedRowIds: [2, 2],
    });

    assert.deepEqual(payload.force_import_row_ids, [2]);
  });

  it("rifiuta selezioni di duplicati non valide", () => {
    for (const id of [1, 3, 999]) {
      assert.throws(() => buildBankConfirmation(fixture(), {
        acknowledged: true,
        forcedRowIds: [id],
      }), /duplicati/);
    }
  });

  it("blocca una bozza senza movimenti attivi", () => {
    const draft = fixture();
    draft.rows.forEach(row => row.is_deleted = true);

    assert.throws(
      () => buildBankConfirmation(draft, { acknowledged: true }),
      /Nessun movimento/
    );
  });

  for (const status of ["confirmed", "discarded", "failed"]) {
    it(`blocca la conferma di documenti ${status}`, () => {
      const draft = fixture();
      draft.status = status;

      assert.throws(
        () => buildBankConfirmation(draft, { acknowledged: true }),
        /non è in attesa/
      );
    });
  }
});
