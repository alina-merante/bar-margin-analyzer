import { useDelayedLoading } from "./useDelayedLoading";
import { useEffect, useState } from "react";
import Papa from "papaparse";
import { useTenantApi } from "../ApiContext";

const PAGE_SIZE = 10;

function formatDate(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  return match
    ? `${match[3]}/${match[2]}/${match[1]}`
    : value;
}

function formatAmount(value) {
  if (!String(value).trim()) return "—";

  const amount = Number(value);

  if (!Number.isFinite(amount)) return value;

  return amount.toLocaleString("it-IT", {
    style: "currency",
    currency: "EUR",
    minimumFractionDigits: 2,
    useGrouping: "always",
  });
}

const LABELS = {
  date: "Data",
  description: "Descrizione",
  amount: "Importo",
};

export default function CsvDocumentPreview({
  fileUrl,
  filename,
  onReady,
  documentId,
  format = "csv",
}) {
  const api = useTenantApi();
  const isExcel = format === "excel";
  const [result, setResult] = useState(null);
  const [page, setPage] = useState(1);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;

    async function loadExcel() {
      const response = await api.fetch(
        `/api/documents/${encodeURIComponent(documentId)}/table-preview`
      );

      if (!response.ok) {
        throw new Error("Non è possibile interpretare correttamente il file Excel.");
      }

      const table = await response.json();

      if (active) {
        setResult({
          fileUrl,
          fields: table.fields || [],
          rows: table.rows || [],
          error: "",
        });
        setPage(1);
      }
    }

    async function load() {
      try {
        if (isExcel) {
          await loadExcel();
          return;
        }

        const response = await fetch(fileUrl, {
          signal: controller.signal,
        });

        if (!response.ok) {
          throw new Error("Documento non disponibile.");
        }

        const text = await response.text();

        const parsed = Papa.parse(text, {
          header: true,
          skipEmptyLines: "greedy",
          transformHeader: (header) => header.trim(),
        });

        if (parsed.errors.length) {
          throw new Error(
            "Non è possibile interpretare correttamente il CSV."
          );
        }

        if (active) {
          setResult({
            fileUrl,
            fields: parsed.meta.fields || [],
            rows: parsed.data,
            error: "",
          });
          setPage(1);
        }
      } catch (error) {
        if (active && error.name !== "AbortError") {
          setResult({
            fileUrl,
            fields: [],
            rows: [],
            error: error.message,
          });
        }
      }
    }

    load();

    return () => {
      active = false;
      controller.abort();
    };
  }, [fileUrl, api, documentId, isExcel]);

  const current =
    result?.fileUrl === fileUrl ? result : null;

  const showCsvLoading = useDelayedLoading(
    !current, api, fileUrl
  );

  useEffect(() => {
    if (current) {
      onReady?.();
    }
  }, [current, onReady]);

  const fields = current?.fields || [];
  const rows = current?.rows || [];

  const isBank = ["date", "description", "amount"]
    .every((field) => fields.includes(field));

  const columns = isBank
    ? ["date", "description", "amount"]
    : fields;

  const pageCount = Math.max(
    1,
    Math.ceil(rows.length / PAGE_SIZE)
  );

  const currentPage = Math.min(page, pageCount);
  const start = (currentPage - 1) * PAGE_SIZE;

  return (
    <div className="csv-document-preview">
      <h3>
        {isBank ? "Movimenti bancari" : "Anteprima CSV"}
      </h3>

      <div className="csv-document-summary">
        <span>Documento</span>
        <strong>{filename}</strong>
      </div>

      {showCsvLoading && <p role="status">Caricamento...</p>}

      {current?.error && (
        <p role="alert">{current.error}</p>
      )}

      {current && !current.error && (
        <>
          <div className="csv-document-table-scroll">
            <table className="csv-document-table">
              <thead>
                <tr>
                  {columns.map((field) => (
                    <th key={field} scope="col">
                      {LABELS[field] || field}
                    </th>
                  ))}
                </tr>
              </thead>

              <tbody>
                {rows
                  .slice(start, start + PAGE_SIZE)
                  .map((row, index) => (
                    <tr key={start + index}>
                      {columns.map((field) => (
                        <td
                          key={field}
                          className={
                            field === "amount"
                              ? "csv-amount"
                              : field === "date"
                                ? "csv-date"
                                : ""
                          }
                        >
                          {field === "date"
                            ? formatDate(row[field] || "")
                            : field === "amount"
                              ? formatAmount(row[field] || "")
                              : row[field] || "—"}
                        </td>
                      ))}
                    </tr>
                  ))}
              </tbody>
            </table>

            {!rows.length && (
              <p>Nessun dato presente nel documento.</p>
            )}
          </div>

          <div className="csv-document-count">
            {rows.length}{" "}
            {isBank
              ? rows.length === 1
                ? "movimento"
                : "movimenti"
              : rows.length === 1
                ? "riga"
                : "righe"}
            {" nel documento originale"}
          </div>

          {pageCount > 1 && (
            <nav
              className="upload-archive-pagination"
              aria-label={`Paginazione anteprima ${isExcel ? "Excel" : "CSV"}`}
            >
              <button
                type="button"
                disabled={currentPage === 1}
                onClick={() => setPage(currentPage - 1)}
              >
                Precedente
              </button>

              <span aria-live="polite">
                {currentPage} / {pageCount}
              </span>

              <button
                type="button"
                disabled={currentPage === pageCount}
                onClick={() => setPage(currentPage + 1)}
              >
                Successiva
              </button>
            </nav>
          )}
        </>
      )}

      <a
        href={fileUrl}
        download={filename}
        className="document-download-link"
      >
        {isExcel ? "Scarica Excel" : "Scarica CSV"}
      </a>
    </div>
  );
}
