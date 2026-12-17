import { describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  createBankImportApi,
  BankImportError,
} from "../src/bankImportApi.js";

const BASE = "/api/bank-imports/drafts";

function setup(body = { id: 10, version: 1 }, status = 200) {
  const calls = [];

  const api = createBankImportApi(async (url, options) => {
    calls.push({ url, options });

    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  });

  return { api, calls };
}

describe("Client API importazione bancaria", () => {
  it("carica il PDF tramite FormData", async () => {
    const { api, calls } = setup({ id: 10 }, 201);

    const file = new Blob(["%PDF-test"], {
      type: "application/pdf",
    });

    const result = await api.upload(file, "2026-07");

    assert.equal(result.id, 10);
    assert.equal(calls[0].url, BASE);
    assert.equal(calls[0].options.method, "POST");
    assert.ok(calls[0].options.body instanceof FormData);
    assert.equal(calls[0].options.body.get("month"), "2026-07");
    assert.equal(
      await calls[0].options.body.get("file").text(),
      "%PDF-test"
    );
    assert.equal(calls[0].options.headers, undefined);
  });

  it("recupera le bozze con i filtri predefiniti", async () => {
    const { api, calls } = setup();

    await api.list();

    assert.equal(
      calls[0].url,
      `${BASE}?status=pending&offset=0&limit=50`
    );
  });

  it("trasmette correttamente filtri e paginazione", async () => {
    const { api, calls } = setup();

    await api.list({
      status: "confirmed",
      offset: 25,
      limit: 25,
    });

    assert.equal(
      calls[0].url,
      `${BASE}?status=confirmed&offset=25&limit=25`
    );
  });

  it("recupera il dettaglio della bozza", async () => {
    const { api, calls } = setup();

    await api.detail(10);

    assert.equal(calls[0].url, `${BASE}/10`);
  });

  const payload = {
    version: 3,
    booking_date: "2026-07-10",
    description: "Bonifico",
    amount: "-120.50",
  };

  const operations = [
    [
      "modifica movimento",
      api => api.updateRow(10, 5, payload),
      "/10/rows/5",
      "PATCH",
      payload,
    ],
    [
      "aggiunta movimento",
      api => api.addRow(10, payload),
      "/10/rows",
      "POST",
      payload,
    ],
    [
      "eliminazione movimento",
      api => api.deleteRow(10, 5, 3),
      "/10/rows/5/delete",
      "POST",
      { version: 3 },
    ],
    [
      "conferma importazione",
      api => api.confirm(10, {
        version: 3,
        review_acknowledged: true,
        duplicate_candidates_seen: { 5: 1 },
        force_import_row_ids: [5],
      }),
      "/10/confirm",
      "POST",
      {
        version: 3,
        review_acknowledged: true,
        duplicate_candidates_seen: { 5: 1 },
        force_import_row_ids: [5],
      },
    ],
    [
      "scarto documento",
      api => api.discard(10, 3, "Documento errato"),
      "/10/discard",
      "POST",
      { version: 3, reason: "Documento errato" },
    ],
  ];

  for (const [name, execute, path, method, expected] of operations) {
    it(`trasmette correttamente: ${name}`, async () => {
      const { api, calls } = setup();

      await execute(api);

      assert.equal(calls[0].url, BASE + path);
      assert.equal(calls[0].options.method, method);
      assert.equal(
        calls[0].options.headers["Content-Type"],
        "application/json"
      );
      assert.deepEqual(
        JSON.parse(calls[0].options.body),
        expected
      );
    });
  }

  it("conserva codice e dettaglio dei conflitti sui duplicati", async () => {
    const detail = {
      code: "duplicate_candidates_changed",
      message: "Verifica nuovamente i duplicati.",
    };

    const { api } = setup({ detail }, 409);

    await assert.rejects(api.confirm(10, {}), error => {
      assert.ok(error instanceof BankImportError);
      assert.equal(error.status, 409);
      assert.equal(error.code, detail.code);
      assert.equal(error.message, detail.message);
      assert.deepEqual(error.detail, detail);
      return true;
    });
  });

  for (const status of [401, 403, 404, 409, 413, 422, 500]) {
    it(`gestisce correttamente l'errore HTTP ${status}`, async () => {
      const { api } = setup({
        detail: "Operazione rifiutata",
      }, status);

      await assert.rejects(api.detail(10), error => {
        assert.ok(error instanceof BankImportError);
        assert.equal(error.status, status);
        assert.equal(error.message, "Operazione rifiutata");
        return true;
      });
    });
  }

  it("gestisce una risposta di errore non JSON", async () => {
    const api = createBankImportApi(async () =>
      new Response("Bad Gateway", { status: 502 })
    );

    await assert.rejects(api.detail(10), error => {
      assert.equal(error.status, 502);
      assert.match(error.message, /502/);
      return true;
    });
  });

  it("rifiuta una risposta di successo non valida", async () => {
    const api = createBankImportApi(async () =>
      new Response("invalid", { status: 200 })
    );

    await assert.rejects(
      api.detail(10),
      /Risposta del server non valida/
    );
  });

  it("propaga gli errori di rete", async () => {
    const api = createBankImportApi(async () => {
      throw new Error("Connessione interrotta");
    });

    await assert.rejects(
      api.detail(10),
      /Connessione interrotta/
    );
  });
});


describe("Conferma del segno bancario", () => {
  for (const amount of ["20.00", "-20.00"]) {
    it(`conferma esplicitamente il segno: ${amount}`, async () => {
      const { api, calls } = setup();

      await api.updateRow(10, 5, {
        version: 3,
        amount,
        confirm_sign: true,
      });

      assert.equal(calls[0].options.method, "PATCH");
      assert.deepEqual(JSON.parse(calls[0].options.body), {
        version: 3,
        amount,
        confirm_sign: true,
      });
    });
  }

  it("non conferma il segno durante una modifica ordinaria", async () => {
    const { api, calls } = setup();

    await api.updateRow(10, 5, {
      version: 3,
      description: "Descrizione corretta",
      amount: "20.00",
    });

    const payload = JSON.parse(calls[0].options.body);
    assert.equal(Object.hasOwn(payload, "confirm_sign"), false);
  });
});
