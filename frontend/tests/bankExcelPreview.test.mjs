import assert from "node:assert/strict";
import test, { after, before } from "node:test";
import React, { act } from "react";
import TestRenderer from "react-test-renderer";
import { createServer } from "vite";

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let server;
let ApiContext;
let CsvDocumentPreview;

before(async () => {
  server = await createServer({
    root: new URL("..", import.meta.url).pathname,
    appType: "custom",
    logLevel: "silent",
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true, include: [] },
  });
  ApiContext = (await server.ssrLoadModule("/src/ApiContext.jsx")).ApiContext;
  CsvDocumentPreview = (
    await server.ssrLoadModule("/src/components/CsvDocumentPreview.jsx")
  ).default;
});
after(async () => { await server?.close(); });

function nodeText(node) {
  if (typeof node === "string" || typeof node === "number") return String(node);
  return (node?.children || []).map(nodeText).join("");
}

async function renderExcelPreview(api) {
  let renderer;
  await act(async () => {
    renderer = TestRenderer.create(
      React.createElement(
        ApiContext.Provider,
        { value: api },
        React.createElement(CsvDocumentPreview, {
          fileUrl: "blob:original-xlsx",
          filename: "estratto.xlsx",
          documentId: 42,
          format: "excel",
        })
      )
    );
  });
  await act(async () => {});
  return renderer;
}

test("anteprima Excel: tabella movimenti dal backend e download dell'originale", async () => {
  const requested = [];
  const renderer = await renderExcelPreview({
    fetch: async (path) => {
      requested.push(path);
      return {
        ok: true,
        json: async () => ({
          fields: ["date", "description", "amount"],
          rows: [
            { date: "2026-07-03", description: "Fornitore Excel Test", amount: "-12.35" },
            { date: "2026-07-04", description: "Incasso POS Excel Test", amount: "1250.10" },
          ],
        }),
      };
    },
  });

  assert.deepEqual(requested, ["/api/documents/42/table-preview"]);
  const text = nodeText(renderer.toJSON());
  assert.match(text, /Movimenti bancari/);
  assert.match(text, /03\/07\/2026/);
  assert.match(text, /Fornitore Excel Test/);
  assert.match(text, /-12,35/);
  assert.match(text, /2 movimenti nel documento originale/);

  const link = renderer.root.findByType("a");
  assert.equal(link.props.href, "blob:original-xlsx");
  assert.equal(link.props.download, "estratto.xlsx");
  assert.equal(nodeText(link).trim(), "Scarica Excel");
});

test("anteprima Excel: errore leggibile se il backend rifiuta il file", async () => {
  const renderer = await renderExcelPreview({
    fetch: async () => ({ ok: false, status: 404, json: async () => ({}) }),
  });

  const alert = renderer.root.findByProps({ role: "alert" });
  assert.match(nodeText(alert), /file Excel/);
  assert.equal(nodeText(renderer.root.findByType("a")).trim(), "Scarica Excel");
});

test("anteprima CSV invariata: legge il file con fetch e non usa l'API Excel", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: true,
    text: async () => "date,description,amount\n2026-07-03,Movimento CSV Test,-5.00\n",
  });
  let renderer;
  try {
    await act(async () => {
      renderer = TestRenderer.create(
        React.createElement(CsvDocumentPreview, {
          fileUrl: "blob:original-csv",
          filename: "estratto.csv",
        })
      );
    });
    await act(async () => {});
  } finally {
    globalThis.fetch = originalFetch;
  }

  const text = nodeText(renderer.toJSON());
  assert.match(text, /Movimento CSV Test/);
  assert.match(text, /1 movimento nel documento originale/);
  assert.equal(nodeText(renderer.root.findByType("a")).trim(), "Scarica CSV");
});
