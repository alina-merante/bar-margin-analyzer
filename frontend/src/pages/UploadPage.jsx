import { useDelayedLoading } from "../components/useDelayedLoading";
import CustomSelect from "../components/CustomSelect";
import CsvDocumentPreview from "../components/CsvDocumentPreview";
import CashDocumentViewer from "../components/CashDocumentViewer";
import { isOversizedNonImage } from "../documentUploadRules.js";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import AlertBanner from "../components/AlertBanner.jsx";
import CameraCapture from "../components/CameraCapture.jsx";
import { useModalFocus } from "../components/useModalFocus.js";
import { useProtectedFiles, useTenantApi } from "../ApiContext";
import { preparePdfWorker } from "../pdfEngine";

import {
  HISTORY_DATE_KIND_CIVIL,
  HISTORY_DATE_KIND_TIMESTAMP,
  compareHistoryEntriesDesc,
  formatCivilDate,
  formatHistoryDate,
} from "../historyDates.js";
import {
  buildCashClosureCorrections,
  CASH_REVIEW_LABELS,
  cashClosureWarnings,
  createCashClosureReviewForm,
  hasMissingCashClosureRequiredFields,
  validateCashClosurePayments,
} from "../cashClosureReview.js";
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
} from "../uploadArchive.js";

function formatHistoryEntryDate(value, kind) {
  if (!value) return "Nessun file caricato";
  return formatHistoryDate(value, kind);
}

function formatBankTransactionDate(start, end) {
  if (!start) return "";

  const startDate = formatCivilDate(start);

  if (!end || end === start) return startDate;

  return `${startDate} – ${formatCivilDate(end)}`;
}

function formatUploadMessage(message) {
  return message.replace(
    /^Import BANK completato:\s*(\d+)\s+righe importate\./,
    (_, count) => {
      const importedCount = Number(count);
      const movementLabel = importedCount === 1 ? "movimento" : "movimenti";
      const importedLabel = importedCount === 1 ? "importato" : "importati";

      return `${importedCount} ${movementLabel} ${importedCount === 1 ? "bancario" : "bancari"} ${importedLabel} correttamente.`;
    }
  );
}

function normalizeInvoiceText(value = "") {
  return String(value)
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9\s]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function getInvoiceNumberDisplay(invoiceNumber) {
  const value = String(invoiceNumber || "").trim();
  if (!value) return "";
  if (/^AUTO-\d+/i.test(value)) return "";
  return value;
}

function getInvoiceCustomerName(invoice = {}) {
  const genericNames = new Set([
    "",
    "sconosciuto",
    "cliente",
    "fornitore",
    "n a",
    "na",
    "-",
  ]);

  const candidates = [
    invoice.supplier,
    invoice.customer_name,
    invoice.customer,
    invoice.counterparty,
    invoice.vendor,
    invoice.ragione_sociale,
    invoice.intestatario,
  ];

  for (const candidate of candidates) {
    const raw = String(candidate || "").trim();
    if (!raw) continue;

    const normalized = normalizeInvoiceText(raw);
    if (!genericNames.has(normalized)) {
      return raw;
    }
  }

  return "Cliente non indicato";
}

function formatInvoiceCategory(invoice = {}, knownCategories = []) {
  const category = String(invoice.category || "").trim();
  if (category) return category;

  const supplier = normalizeInvoiceText(invoice.supplier || "");
  const invoiceNumber = normalizeInvoiceText(invoice.invoice_number || "");

  const matchedKnownCategory = knownCategories.find((item) => {
    const normalizedCategory = normalizeInvoiceText(item);
    if (!normalizedCategory) return false;

    if (supplier.includes(normalizedCategory)) return true;

    const categoryTokens = normalizedCategory
      .split(" ")
      .filter((token) => token.length >= 4);

    return categoryTokens.some((token) => supplier.includes(token));
  });

  if (matchedKnownCategory) return matchedKnownCategory;

  if (
    supplier === "cliente" &&
    (invoiceNumber.startsWith("tc ") || invoiceNumber.startsWith("tc-"))
  ) {
    return "Caffe";
  }

  if (
    supplier.includes("caff") ||
    supplier.includes("vergnano") ||
    supplier.includes("torrefazione")
  ) {
    return "Caffe";
  }
  if (supplier.includes("latte") || supplier.includes("lattiero")) return "Latticini";
  if (supplier.includes("dolci") || supplier.includes("pane") || supplier.includes("pastic")) {
    return "Pasticceria";
  }
  if (
    supplier.includes("bevande") ||
    supplier.includes("drink") ||
    supplier.includes("birra") ||
    supplier.includes("wine")
  ) {
    return "Bevande";
  }
  if (supplier.includes("serviz") || supplier.includes("copywriter") || supplier.includes("consul")) {
    return "Servizi";
  }
  if (
    supplier.includes("utenz") ||
    supplier.includes("energia") ||
    supplier.includes("luce") ||
    supplier.includes("gas")
  ) {
    return "Utenze";
  }

  if (supplier) return "Altro";

  return "Categoria non assegnata";
}

function getDocumentPreviewUrl(document) {
  return document?.preview_url || document?.file_url || "";
}

function getDocumentFileUrl(document) {
  return document?.file_url || "";
}

function isBankExcelDocument(document) {
  return (
    document?.section === "bank" &&
    ["XLSX", "XLS"].includes((document.document_type || "").toUpperCase())
  );
}

function usesTablePreview(document) {
  return (
    (document?.document_type || "").toUpperCase() === "CSV" ||
    isBankExcelDocument(document)
  );
}

// Componente React per gestire il caricamento e gli errori delle immagini
function DocumentPreview({ document, onReady }) {
  const [imageErrors, setImageErrors] = useState(new Set());
  const preview = useProtectedFiles([getDocumentPreviewUrl(document)]);
  const file = useProtectedFiles([getDocumentFileUrl(document)]);

  // Azzera gli errori quando il documento cambia
  useEffect(() => {
    setImageErrors(new Set());
  }, [document?.id]);

  useEffect(() => {
    if (
      document &&
      !preview.loading &&
      !file.loading &&
      (
        preview.error ||
        file.error ||
        !file.urls[0] ||
        !usesTablePreview(document)
      )
    ) {
      onReady?.();
    }
  }, [document, preview.loading, file.loading,
      preview.error, file.error, file.urls, onReady]);

  const showDocumentLoading = useDelayedLoading(
    preview.loading || file.loading,
    document?.id
  );

  if (!document) return null;

  const documentType = (document.document_type || "").toUpperCase();
  const fileUrl = file.urls[0];

  // Split preview URLs solo se esiste e non è vuota
  const previewUrls = preview.urls;

  if (preview.loading || file.loading) {
    return showDocumentLoading
      ? <p role="status">Caricamento documento...</p>
      : null;
  }
  if (preview.error || file.error) return <p role="alert">{preview.error || file.error}</p>;

  // Handler per errore di caricamento immagine
  const handleImageError = (url) => {
    setImageErrors(prev => new Set([...prev, url]));
  };

  // Handler per caricamento riuscito
  const handleImageLoad = (url) => {
    setImageErrors(prev => {
      const newSet = new Set(prev);
      newSet.delete(url);
      return newSet;
    });
  };

  // Immagini direttamente visualizzabili (PNG, JPG, JPEG, WebP)
  if (["PNG", "JPG", "JPEG", "WEBP"].includes(documentType)) {
    // Usa preview_url se disponibile, altrimenti file_url
    const imagesToShow = previewUrls.length > 0 ? previewUrls : (fileUrl ? [fileUrl] : []);

    if (imagesToShow.length > 0) {
      // Se TUTTE le immagini hanno errore, mostra fallback
      const allImagesHaveErrors = imagesToShow.length > 0 &&
                                  imagesToShow.every(url => imageErrors.has(url));

      if (allImagesHaveErrors) {
        return (
          <div className="invoice-preview-empty">
            <h3>Anteprima non disponibile</h3>
            <p>Il file originale non è stato trovato. Contatta l'amministratore.</p>
          </div>
        );
      }

      return (
        <div className="document-preview-scroll">
          {imagesToShow.map((url, index) => (
            !imageErrors.has(url) && (
              <img
                key={url}
                src={url}
                alt={`${document.original_filename || "Documento"} ${imagesToShow.length > 1 ? `- Pagina ${index + 1}` : ""}`}
                className="document-preview-image"
                onLoad={(e) => {
                  handleImageLoad(url);
                  e.target.style.opacity = "1";
                }}
                onError={() => handleImageError(url)}
                style={{ opacity: "0.5", transition: "opacity 0.3s ease" }}
              />
            )
          ))}
        </div>
      );
    }
    // Se no preview_url e no file_url, mostra unavailable
    return (
      <div className="invoice-preview-empty">
        <h3>Anteprima non disponibile</h3>
        <p>Il documento è stato salvato, ma non è disponibile un'anteprima.</p>
      </div>
    );
  }

  // PDF - mostra immagini preview (già convertite dal backend)
  if (documentType === "PDF") {
    if (previewUrls.length > 0) {
      // Se TUTTE le immagini PDF hanno errore
      const allImagesHaveErrors = previewUrls.length > 0 &&
                                  previewUrls.every(url => imageErrors.has(url));

      if (allImagesHaveErrors) {
        return (
          <div className="invoice-preview-empty">
            <h3>Anteprima non disponibile</h3>
            <p>Il file PDF è stato salvato, ma l'anteprima non è disponibile.</p>
          </div>
        );
      }

      return (
        <div className="document-preview-scroll">
          {previewUrls.map((url, index) => (
            !imageErrors.has(url) && (
              <img
                key={url}
                src={url}
                alt={`PDF - Pagina ${index + 1}`}
                className="document-preview-image"
                onLoad={(e) => {
                  handleImageLoad(url);
                  e.target.style.opacity = "1";
                }}
                onError={() => handleImageError(url)}
                style={{ opacity: "0.5", transition: "opacity 0.3s ease" }}
              />
            )
          ))}
        </div>
      );
    }
    // Fallback per PDF senza preview
    return (
      <div className="invoice-preview-empty">
        <h3>Anteprima non disponibile</h3>
        <p>Il file PDF è stato salvato, ma l'anteprima non è disponibile.</p>
      </div>
    );
  }

  if (documentType === "CSV" && fileUrl) {
    return (
      <CsvDocumentPreview
        key={document.id}
        fileUrl={fileUrl}
        filename={document.original_filename}
        onReady={onReady}
      />
    );
  }

  if (isBankExcelDocument(document) && fileUrl) {
    return (
      <CsvDocumentPreview
        key={document.id}
        fileUrl={fileUrl}
        filename={document.original_filename}
        onReady={onReady}
        documentId={document.id}
        format="excel"
      />
    );
  }

  // TXT e fallback CSV
  if (documentType === "TXT" || documentType === "CSV") {
    if (fileUrl) {
      return (
        <div className="document-preview-text-link">
          <h3>Documento testuale</h3>
          <p>Questo è un file di testo. Scaricalo per visualizzarne il contenuto.</p>
          <a href={fileUrl} download={document.original_filename} className="document-download-link">
            Scarica {documentType}
          </a>
        </div>
      );
    }
    // Fallback se no file_url per TXT
    return (
      <div className="invoice-preview-empty">
        <h3>Anteprima non disponibile</h3>
        <p>Il file di testo è stato salvato, ma non è più accessibile.</p>
      </div>
    );
  }

  // Fallback per formati non supportati
  return (
    <div className="invoice-preview-empty">
      <h3>Anteprima non disponibile</h3>
      <p>Il documento è stato salvato, ma non è disponibile un'anteprima per il formato {documentType || "sconosciuto"}.</p>
      {fileUrl && (
        <a href={fileUrl} download={document.original_filename} className="document-download-link">
          Scarica documento
        </a>
      )}
    </div>
  );
}


export function CashClosureReprocessComparison({ preview, busy, onConfirm, onCancel }) {
  return (
    <div className="cash-review-anomalies">
      <strong>Confronta i valori prima di confermare</strong>
      <p>La conferma sostituisce i valori attuali, incluse eventuali correzioni manuali. I valori precedenti restano nello storico.</p>
      <div className="cash-review-comparison-scroll">
      <table className="cash-review-comparison">
        <thead><tr><th>Campo</th><th>Valore attuale</th><th>Nuova lettura OCR</th></tr></thead>
        <tbody>
          {Object.entries(CASH_REVIEW_LABELS).map(([field, label]) => (
            <tr key={field}>
              <th scope="row">{label}</th>
              <td>{preview.previous[field] ?? "Non rilevato"}</td>
              <td>{preview.proposed[field] ?? "Non rilevato"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      <div className="cash-review-actions">
        <button type="button" disabled={busy} onClick={onConfirm}>
          Conferma rielaborazione
        </button>
        <button type="button" disabled={busy} onClick={onCancel}>
          Annulla
        </button>
      </div>
    </div>
  );
}

function CashReviewAmountInput({ value, onChange }) {
  const [editing, setEditing] = useState(false);

  const numericValue = Number(value);

  const displayValue =
    value === "" || value == null
      ? ""
      : Number.isFinite(numericValue)
        ? numericValue.toLocaleString("it-IT", {
            useGrouping: "always",
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
          })
        : String(value);

  return (
    <input
      type={editing ? "number" : "text"}
      inputMode="decimal"
      min="0"
      step="0.01"
      value={editing ? (value ?? "") : displayValue}
      onFocus={() => setEditing(true)}
      onBlur={() => setEditing(false)}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

export function CashClosureReviewCard({
  review,
  onCorrect,
  onVerify,
  onUnverify,
  onApprove,
  onReject,
  onReprocess,
  compactMobile = false,
  selectedMonth,
}) {
  const [form, setForm] = useState(() => createCashClosureReviewForm(review));
  const [baseline, setBaseline] = useState(review);
  const [busy, setBusy] = useState(false);
  const [busyAction, setBusyAction] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState(null);
  const [message, setMessage] = useState("");

  const corrections = buildCashClosureCorrections(baseline, form);
  const hasChanges = Object.keys(corrections).length > 0;
  const changedExternally = JSON.stringify(review) !== JSON.stringify(baseline);
  useEffect(() => {
    if (changedExternally && !hasChanges && !preview && !busy) {
      setBaseline(review);
      setForm(createCashClosureReviewForm(review));
    }
  }, [review, changedExternally, hasChanges, preview, busy]);
  const warnings = cashClosureWarnings(review);

  const closureDate = form.date
    ? new Date(`${form.date.slice(0, 10)}T12:00:00`)
    : null;

  const closureMonth = form.date?.slice(0, 7);

  const differentMonth = Boolean(
    selectedMonth &&
    closureMonth &&
    closureDate &&
    !Number.isNaN(closureDate.getTime()) &&
    closureMonth !== selectedMonth
  );

  function formatReviewMonth(value) {
    const date = new Date(`${value}-01T12:00:00`);
    return Number.isNaN(date.getTime())
      ? value
      : date.toLocaleDateString("it-IT", {
          month: "long",
          year: "numeric",
        });
  }

  const closureMonthLabel = closureMonth
    ? formatReviewMonth(closureMonth)
    : "";

  const selectedMonthLabel = selectedMonth
    ? formatReviewMonth(selectedMonth)
    : "";

  const approvalDisabled =
    busy ||
    !review.verification ||
    !review.can_approve ||
    changedExternally ||
    !!preview ||
    hasChanges ||
    !form.date ||
    !form.closure_number.trim() ||
    form.total_amount === "" ||
    validateCashClosurePayments(
      form.total_amount,
      form.cash_amount,
      form.card_amount
    ).exceedsTotal;

  const closureTitle =
    closureDate && !Number.isNaN(closureDate.getTime())
      ? `Chiusura del ${closureDate.toLocaleDateString("it-IT", {
          day: "numeric",
          month: "long",
          year: "numeric",
        })}`
      : "Chiusura senza data";

  const closureStatus = review.verification
    ? "Verificata · Da approvare"
    : "Da verificare";
  const paymentValidation = validateCashClosurePayments(
    form.total_amount,
    form.cash_amount,
    form.card_amount
  );


  function requestApproval(event) {
    if (approvalDisabled) return;

    if (!differentMonth) {
      submit("approve");
      return;
    }

    const dialog = event.currentTarget
      .closest(".cash-review-card")
      ?.querySelector(".cash-review-month-dialog");

    if (dialog && !dialog.open) {
      dialog.showModal();
      dialog.querySelector(".cash-review-dialog-heading")
        ?.focus({ preventScroll: true });
    }
  }

  function requestDiscard(event) {
    if (busy || preview || changedExternally ||
        hasChanges || !review.can_approve) return;

    const dialog = event.currentTarget
      .closest(".cash-review-card")
      ?.querySelector(".cash-review-discard-dialog");

    if (dialog && !dialog.open) {
      dialog.showModal();
      dialog.querySelector(".cash-review-dialog-heading")
        ?.focus({ preventScroll: true });
    }
  }

  async function submit(action) {
    if (busy) return;
    setBusyAction(action);
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (action === "correct") {
        const result = await onCorrect(review.id, corrections);
        setBaseline(result);
        setForm(createCashClosureReviewForm(result));
        setMessage("");
      } else if (action === "verify") {
        const result = await onVerify(review.id);
        setBaseline(result);
        setForm(createCashClosureReviewForm(result));
        setMessage("");
      } else if (action === "unverify") {
        const result = await onUnverify(review.id);
        setBaseline(result);
        setForm(createCashClosureReviewForm(result));
      } else if (action === "approve") {
        await onApprove(review.id);
      } else {
        await onReject(review.id);
      }
    } catch (requestError) {
      setError(requestError instanceof TypeError
        ? "Impossibile contattare il server. Controlla la connessione e riprova."
        : requestError.message || "Operazione non riuscita.");
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  }

  function updateField(field, value) {
    if (busy) return;
    setPreview(null);
    setForm((current) => ({ ...current, [field]: value }));
  }

  async function reprocess(confirm = false) {
    if (busy) return;
    setBusyAction(confirm ? "reprocess-confirm" : "reprocess");
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await onReprocess(review.id, confirm ? preview : null);
      if (confirm) {
        setBaseline(result);
        setForm(createCashClosureReviewForm(result));
        setPreview(null);
        setMessage("");
      } else {
        setPreview(result);
      }
    } catch (requestError) {
      setPreview(null);
      setError(requestError instanceof TypeError
        ? "Impossibile contattare il server. Controlla la connessione e riprova."
        : requestError.message || "Rielaborazione non riuscita.");
    } finally {
      setBusy(false);
      setBusyAction("");
    }
  }

  return (
    <article
      data-verification-busy={
        busyAction === "verify" || busyAction === "unverify"
          ? "true" : undefined
      }
      className={`cash-review-card${
      compactMobile ? " cash-review-compact" : ""
    }${
      expanded || hasChanges || busy || preview || error || message
        ? " cash-review-expanded" : ""
    }`}>
      {compactMobile && (
        <button
          type="button"
          className="cash-review-mobile-summary"
          aria-expanded={Boolean(
            expanded || hasChanges || busy || preview || error || message
          )}
          disabled={Boolean(
            hasChanges || busy || preview || error || message
          )}
          onClick={() => setExpanded((current) => !current)}
        >
          <span className="cash-review-summary-top">
            <strong>
              {closureTitle}
            </strong>
            <span className={`cash-review-status ${
              review.verification ? "is-verified" : "is-pending"
            }`}>
              {closureStatus}
            </span>
          </span>

          {differentMonth && (
            <span className="cash-review-month-notice">
              Sarà contabilizzata a {closureMonthLabel}
            </span>
          )}

          <span className="cash-review-summary-bottom">
            <strong>
              {form.total_amount === ""
                ? "Importo non noto"
                : new Intl.NumberFormat("it-IT", {
                    style: "currency",
                    currency: "EUR",
                    useGrouping: "always",
                  }).format(Number(form.total_amount))}
            </strong>

            <svg
              className="cash-review-summary-chevron"
              width="20"
              height="20"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="m6 9 6 6 6-6"/>
            </svg>
          </span>
        </button>
      )}

      <div className="cash-review-details">
      <header className="cash-review-heading">
        <div className="cash-review-title-row">
          <h3>{closureTitle}</h3>
          <span className={`cash-review-status ${
            review.verification ? "is-verified" : "is-pending"
          }`}>
            {closureStatus}
          </span>
        </div>

        <div className="cash-review-document-row">
          <div className="cash-review-document-info">
            {review.created_at &&
              !Number.isNaN(new Date(review.created_at).getTime()) && (
                <p>Caricata il {new Date(review.created_at).toLocaleString("it-IT")}</p>
            )}
          </div>

          <CashDocumentViewer fileUrl={review.document?.file_url} />
        </div>


      </header>

      {differentMonth && (
        <div className="cash-review-month-notice" role="status">
          <svg width="18" height="18" viewBox="0 0 24 24"
               fill="none" stroke="currentColor"
               strokeWidth="1.7" aria-hidden="true">
            <rect x="3" y="5" width="18" height="16" rx="2"/>
            <path d="M16 3v4M8 3v4M3 10h18"/>
            <path d="M12 13v4m0 2h.01"/>
          </svg>
          <span>
            Questa chiusura sarà contabilizzata nel mese di {closureMonthLabel}.
          </span>
        </div>
      )}

      {warnings.length > 0 ? (
        <div className="cash-review-anomalies">
          {warnings.length === 1 &&
           warnings[0] === "Confronta i dati inseriti automaticamente con il documento originale." ? (
            <p>Verifica che i dati corrispondano al documento originale.</p>
          ) : (
            <ul>
              {warnings.map((warning) => (
                <li key={warning}>
                  {warning === "Confronta i dati inseriti automaticamente con il documento originale."
                    ? "Verifica che i dati corrispondano al documento originale."
                    : warning}
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
      {review.receipts_total != null ? (
        <p>Totale scontrini rilevato: {review.receipts_total} € (non è il totale complessivo).</p>
      ) : null}

      {hasMissingCashClosureRequiredFields(form) ? (
        <div className="cash-review-anomalies" role="status">
          <strong>Dati della chiusura incompleti</strong>
          <p>
            Per procedere, completa la data, il numero della chiusura
            e il totale riportato sul documento originale.
          </p>
        </div>
      ) : null}

      <fieldset className="cash-review-fields" disabled={
        (busy && busyAction !== "verify" && busyAction !== "unverify")
        || !!preview || !review.can_edit
      }>
        <label>
          Data
          <input
            type="date"
            readOnly={
              busy &&
              busyAction !== "verify" &&
              busyAction !== "unverify"
            }
            value={form.date}
            onChange={(event) => updateField("date", event.target.value)}
          />
        </label>
        <label>
          Numero chiusura
          <input
            value={form.closure_number}
            onChange={(event) => updateField("closure_number", event.target.value)}
          />
        </label>
        <label>
          Numero scontrini
          <input
            type="number"
            min="0"
            max="999999"
            step="1"
            value={form.receipts_count}
            onChange={(event) => updateField("receipts_count", event.target.value)}
          />
        </label>
        <label>
          Totale (€)
          <CashReviewAmountInput
            value={form.total_amount}
            onChange={(value) => updateField("total_amount", value)}
          />
        </label>
        <label>
          Contanti (€)
          <CashReviewAmountInput
            value={form.cash_amount}
            onChange={(value) => updateField("cash_amount", value)}
          />
        </label>
        <label>
          POS (€)
          <CashReviewAmountInput
            value={form.card_amount}
            onChange={(value) => updateField("card_amount", value)}
          />
        </label>
      </fieldset>

      {paymentValidation.exceedsTotal ? (
        <p className="cash-review-error" role="alert">
          La somma di contanti e POS supera il totale della chiusura. Correggi gli importi prima di approvare.
        </p>
      ) : paymentValidation.incomplete && form.total_amount !== "" ? (
        <div className="cash-review-anomalies" role="status">
          Controlla gli importi dei contanti e dei pagamenti POS sul documento.
        </div>
      ) : paymentValidation.unallocatedCents !== null ? (
        <div className="cash-review-anomalies" role="status">
          Differenza tra il totale e i pagamenti indicati:{" "}
          {new Intl.NumberFormat("it-IT", {
            style: "currency",
            currency: "EUR",
          }).format(paymentValidation.unallocatedCents / 100)}.
        </div>
      ) : null}
      {error ? <p className="cash-review-error" role="alert">{error}</p> : null}
      {message ? <p role="status">{message}</p> : null}

      {changedExternally && (hasChanges || preview) && !busy ? (
        <p className="cash-review-error" role="alert">
          La scheda è stata aggiornata. Annulla le modifiche o il confronto e verifica i nuovi dati prima di continuare.
        </p>
      ) : null}
      {preview && !changedExternally ? (
        <CashClosureReprocessComparison
          preview={preview}
          busy={busy}
          onConfirm={() => reprocess(true)}
          onCancel={() => setPreview(null)}
        />
      ) : null}
      {preview && changedExternally ? (
        <div className="cash-review-actions">
          <button type="button" disabled={busy} onClick={() => setPreview(null)}>Annulla confronto</button>
        </div>
      ) : null}
      {hasChanges ? <p className="cash-review-hint">Salva o annulla le modifiche prima di rileggere il documento.</p> : null}
      <div className="cash-review-actions">
        {review.can_edit ? (
          <button className="cash-action-secondary" type="button" disabled={busy || hasChanges || !!preview || changedExternally} onClick={() => reprocess()}>
            <span className={`cash-action-label${busyAction.startsWith("reprocess") ? " is-processing" : ""}`}>Rileggi documento</span>
          </button>
        ) : null}
        {review.can_edit ? (
          <button className="cash-action-secondary"
            type="button"
            disabled={busy || !!preview || !hasChanges || changedExternally}
            onClick={() => submit("correct")}
          >
            <span className={`cash-action-label${busyAction === "correct" ? " is-processing" : ""}`}>Salva modifiche</span>
          </button>
        ) : null}
        {hasChanges ? (
          <button type="button" disabled={busy} onClick={() => {
            setBaseline(review);
            setForm(createCashClosureReviewForm(review));
          }}>
            Annulla modifiche
          </button>
        ) : null}

        {review.can_verify && !review.verification ? (
          <button className="cash-action-primary"
            type="button"
            disabled={
              busy ||
              hasChanges ||
              !!preview ||
              changedExternally ||
              hasMissingCashClosureRequiredFields(form) ||
              paymentValidation.exceedsTotal
            }
            onClick={() => submit("verify")}
          >
            <span className={`cash-action-label${busyAction === "verify" ? " is-processing" : ""}`}>Conferma dati</span>
          </button>
        ) : null}
        {review.can_verify && review.verification && onUnverify && (
          <button
            className="cash-action-secondary cash-action-unverify"
            type="button"
            disabled={busy || hasChanges || !!preview || changedExternally}
            onClick={() => submit("unverify")}
          >
            <span className={`cash-action-label${busyAction === "unverify" ? " is-processing" : ""}`}>Annulla verifica</span>
          </button>
        )}
        <button className={`cash-action-primary${
            review.verification ? " cash-action-approved-ready" : ""
          }`}
          type="button"
          disabled={
            busy ||
            !review.verification ||
            !review.can_approve ||
            changedExternally ||
            !!preview ||
            paymentValidation.exceedsTotal ||
            hasChanges ||
            !form.date ||
            !form.closure_number.trim() ||
            form.total_amount === ""
          }
          onClick={requestApproval}
        >
          <span className={`cash-action-label${busyAction === "approve" ? " is-processing" : ""}`}>Approva</span>
        </button>
        {!review.can_approve ? (
          <p className="cash-review-hint">L'approvazione è riservata al proprietario del bar o all'amministratore globale.</p>
        ) : null}
        {review.can_approve ? (
          <button
            type="button"
            className="cash-review-reject"
            disabled={busy || !!preview || changedExternally || hasChanges}
            onClick={requestDiscard}
          >
            <span className={`cash-action-label${busyAction === "reject" ? " is-processing" : ""}`}>Scarta chiusura</span>
          </button>
        ) : null}
      </div>
      </div>

      <dialog className="cash-review-month-dialog"
              aria-label="Chiusura di un altro mese">
        <div className="cash-review-dialog-content">
          <div className="cash-review-dialog-heading" tabIndex={-1}>
            <svg width="23" height="23" viewBox="0 0 24 24"
                 fill="none" stroke="currentColor"
                 strokeWidth="1.7" aria-hidden="true">
              <rect x="3" y="5" width="18" height="16" rx="2"/>
              <path d="M16 3v4M8 3v4M3 10h18"/>
              <path d="M12 13v4m0 2h.01"/>
            </svg>
            <h3>Chiusura di un altro mese</h3>
          </div>

          <p>
            La chiusura che stai approvando appartiene
            a un mese diverso da quello selezionato.
          </p>

          <dl className="cash-review-dialog-values">
            <div>
              <dt>Mese selezionato</dt>
              <dd>{selectedMonthLabel}</dd>
            </div>
            <div>
              <dt>Mese della chiusura</dt>
              <dd>{closureMonthLabel}</dd>
            </div>
            <div>
              <dt>Importo totale</dt>
              <dd>
                {form.total_amount === ""
                  ? "Non disponibile"
                  : new Intl.NumberFormat("it-IT", {
                      style: "currency",
                      currency: "EUR",
                      useGrouping: "always",
                    }).format(Number(form.total_amount))}
              </dd>
            </div>
          </dl>

          <div className="cash-review-dialog-destination">
            <span>Mese di contabilizzazione</span>
            <strong>{closureMonthLabel}</strong>
          </div>

          <div className="cash-review-dialog-actions">
            <button type="button"
                    className="cash-action-secondary"
                    onClick={(event) =>
                      event.currentTarget.closest("dialog").close()
                    }>
              Annulla
            </button>

            <button type="button"
                    className="cash-action-primary"
                    disabled={approvalDisabled || !differentMonth}
                    onClick={(event) => {
                      if (approvalDisabled || !differentMonth) return;
                      event.currentTarget.closest("dialog").close();
                      submit("approve");
                    }}>
              Conferma approvazione
            </button>
          </div>
        </div>
      </dialog>

      <dialog
        className="cash-review-month-dialog cash-review-discard-dialog"
        aria-label="Scarta chiusura di cassa"
      >
        <div className="cash-review-dialog-content">
          <div className="cash-review-dialog-heading" tabIndex={-1}>
            <svg width="23" height="23" viewBox="0 0 24 24"
                 fill="none" stroke="currentColor"
                 strokeWidth="1.7" aria-hidden="true">
              <path d="M12 3 2 21h20L12 3Z"/>
              <path d="M12 9v5m0 3h.01"/>
            </svg>
            <h3>Scarta chiusura di cassa</h3>
          </div>

          <p>Vuoi escludere questa chiusura dalla contabilità?</p>

          <dl className="cash-review-dialog-values">
            <div>
              <dt>Data chiusura</dt>
              <dd>{form.date
                ? form.date.split("-").reverse().join("/")
                : "Non disponibile"}</dd>
            </div>
            <div>
              <dt>Importo totale</dt>
              <dd>{form.total_amount === ""
                ? "Non disponibile"
                : new Intl.NumberFormat("it-IT", {
                    style: "currency",
                    currency: "EUR",
                    useGrouping: "always",
                  }).format(Number(form.total_amount))}</dd>
            </div>
          </dl>

          <p>
            La chiusura non verrà contabilizzata.
            Potrai recuperarla nello Storico, nella sezione Scartate.
          </p>

          <div className="cash-review-dialog-actions">
            <button type="button"
                    className="cash-action-secondary"
                    onClick={(event) =>
                      event.currentTarget.closest("dialog").close()
                    }>
              Annulla
            </button>
            <button type="button"
                    className="cash-action-primary cash-action-discard"
                    disabled={busy || hasChanges || !!preview ||
                              changedExternally || !review.can_approve}
                    onClick={(event) => {
                      if (busy || hasChanges || preview ||
                          changedExternally || !review.can_approve) return;
                      event.currentTarget.closest("dialog").close();
                      submit("reject");
                    }}>
              Conferma scarto
            </button>
          </div>
        </div>
      </dialog>
    </article>
  );
}

export default function UploadPage({
  activeBarPermissions = [],
  isOwner = false,
  month,
  handleUpload,
  handleBankPdfUpload,
  uploading,
  uploadMessage,
  uploadMessageVariant = "success",
  uploadError,
  handleInvoiceDocumentUpload,
  invoiceCategories = [],
  invoices = [],
  handleDeleteInvoice,
  clearDocumentMessages,
  dismissUploadFeedback,

  documents = [],
  cashClosureReviews = [],
  cashClosureLoading = false,
  cashClosureLoadError = "",
  cashClosureRefreshWarning = "",
  retryCashClosureLoad,
  handleCorrectCashClosure,
  handleVerifyCashClosure,
  handleUnverifyCashClosure,
  handleApproveCashClosure,
  handleRejectCashClosure,
  handleReprocessCashClosure,
  handleGenericDocumentUpload,
  handleDeleteDocument,
  documentUploading,
  documentUploadMessage,
  documentUploadError,
  documentUploadWarnings,
  documentDeleteError,
}) {
  const navigate = useNavigate();
  const api = useTenantApi();

  const permissions = new Set(activeBarPermissions);
  const hasPermission = (permission) =>
    isOwner || permissions.has(permission);

  const canViewCashClosures =
    hasPermission("cash_closures.view_own") ||
    hasPermission("cash_closures.view_all");

  const canUploadCash = hasPermission("cash_closures.upload");
  const availableUploadCategories = getAvailableUploadCategories(
    activeBarPermissions,
    isOwner
  );
  const canReadBankDocuments =
    hasPermission("documents.view_own") ||
    hasPermission("documents.view_all");

  const canCorrectBankEntry = (entry) =>
    entry.kind === "document" &&
    entry.raw?.section === "bank" &&
    entry.raw?.bank_import_status === "pending" &&
    Boolean(entry.raw?.bank_import_draft_id) &&
    canReadBankDocuments &&
    (hasPermission("documents.edit") ||
      hasPermission("documents.review"));

  const canDeleteHistoryEntry = (entry) => {

    if (entry.kind === "invoice") {
      return hasPermission("invoices.delete") && Boolean(handleDeleteInvoice);
    }

    const isCashDocument = isCashClosureDocument(entry.raw);
    const requiredPermission = isCashDocument
      ? "cash_closures.delete"
      : "documents.delete";

    return hasPermission(requiredPermission) && Boolean(handleDeleteDocument);
  };

  const [activeUploadCategory, setActiveUploadCategory] = useState("invoices");
  const [archiveCategory, setArchiveCategory] = useState("all");
  const [archiveStatus, setArchiveStatus] = useState("all");
  const [archiveSearch, setArchiveSearch] = useState("");
  const [historyPage, setHistoryPage] = useState(1);
  const [cashClosureHistorySnapshot, setCashClosureHistorySnapshot] = useState(null);
  const [cashClosureFilter, setCashClosureFilter] = useState("month");
  const [selectedOtherDocument, setSelectedOtherDocument] = useState(null);
  const [selectedInvoiceWithoutDocument, setSelectedInvoiceWithoutDocument] = useState(null);
  const documentPreviewRef = useRef(null);
  const [readyArchiveDocument, setReadyArchiveDocument] = useState(null);

  const archivePreviewReady =
    !usesTablePreview(selectedOtherDocument) ||
    readyArchiveDocument === selectedOtherDocument?.id;

  const archiveViewerUrl = selectedOtherDocument
    ? getDocumentFileUrl(selectedOtherDocument)
    : "";

  const useSharedArchiveViewer =
    /[.](png|jpe?g|webp)$/i.test(archiveViewerUrl) ||
    (
      selectedOtherDocument?.section === "bank" &&
      /\.pdf$/i.test(archiveViewerUrl)
    );

  const invoiceWithoutDocumentPreviewRef = useRef(null);
  const [documentToDelete, setDocumentToDelete] = useState(null);
  const activeUploadModal = documentToDelete
    ? ".upload-delete-modal"
    : selectedInvoiceWithoutDocument ||
        (selectedOtherDocument &&
         !useSharedArchiveViewer &&
         archivePreviewReady)
      ? ".invoice-preview-modal.only-document"
      : null;
  useModalFocus(activeUploadModal);

  const [deletingDocument, setDeletingDocument] = useState(false);
  const [localDocumentMessage, setLocalDocumentMessage] = useState("");
  const cashClosureInputRef = useRef(null);
  const invoiceInputRef = useRef(null);
  const bankInputRef = useRef(null);
  const cashLedgerInputRef = useRef(null);
  const otherDocumentInputRef = useRef(null);

  const selectedUploadCategory = availableUploadCategories.some(
    ({ id }) => id === activeUploadCategory
  )
    ? activeUploadCategory
    : availableUploadCategories[0]?.id;

  const cashDocumentKey = useMemo(
    () => documents
      .filter((document) => isCashClosureDocument(document))
      .map((document) => `${document.id}:${document.status}`)
      .sort()
      .join(","),
    [documents]
  );

  useEffect(() => {
    if (!api || !canViewCashClosures || !month || !cashDocumentKey) return undefined;

    const controller = new AbortController();

    async function loadCashClosureHistory() {
      try {
        const response = await api.fetch(
          `/api/cash-closures/history?month=${encodeURIComponent(month)}`
        );
        if (!response.ok) return;

        const history = await response.json();
        if (!controller.signal.aborted && Array.isArray(history)) {
          setCashClosureHistorySnapshot({ api, month, history });
        }
      } catch (requestError) {
        if (requestError.name !== "AbortError") return;
      }
    }

    loadCashClosureHistory();
    return () => controller.abort();
  }, [api, canViewCashClosures, month, cashDocumentKey]);

  const cashClosureStatusByDocument = useMemo(() => {
    const statuses = new Map();
    if (!canViewCashClosures) return statuses;

    if (cashClosureHistorySnapshot?.api === api &&
        cashClosureHistorySnapshot?.month === month) {
      for (const item of cashClosureHistorySnapshot.history) {
        statuses.set(String(item.document_id), item.status);
      }
    }

    for (const review of cashClosureReviews) {
      if (review.document?.id && review.status && !statuses.has(String(review.document.id))) {
        statuses.set(String(review.document.id), review.status);
      }
    }

    return statuses;
  }, [api, canViewCashClosures, cashClosureHistorySnapshot, cashClosureReviews, month]);

  useEffect(() => {
    if (useSharedArchiveViewer) return undefined;
    if (!selectedOtherDocument && !selectedInvoiceWithoutDocument) return undefined;

    function handlePreviewPointerDown(event) {
      const clickedInsideDocumentPreview =
        documentPreviewRef.current?.contains(event.target) ||
        invoiceWithoutDocumentPreviewRef.current?.contains(event.target);
      if (!clickedInsideDocumentPreview) {
        setSelectedOtherDocument(null);
        setSelectedInvoiceWithoutDocument(null);
      }
    }

    function handlePreviewKeyDown(event) {
      if (event.key === "Escape") {
        setSelectedOtherDocument(null);
        setSelectedInvoiceWithoutDocument(null);
      }
    }

    document.addEventListener("pointerdown", handlePreviewPointerDown);
    document.addEventListener("keydown", handlePreviewKeyDown);

    return () => {
      document.removeEventListener("pointerdown", handlePreviewPointerDown);
      document.removeEventListener("keydown", handlePreviewKeyDown);
    };
  }, [selectedOtherDocument, selectedInvoiceWithoutDocument, useSharedArchiveViewer]);

  useEffect(() => {
    setSelectedOtherDocument(null);
    setSelectedInvoiceWithoutDocument(null);
  }, [archiveCategory]);

  const [cashUploadError, setCashUploadError] = useState("");
  const [otherUploadError, setOtherUploadError] = useState("");
  const [uploadFormatError, setUploadFormatError] = useState("");

  async function handleValidatedUpload(file, category, uploadHandler) {
    if (!file) return;

    const formatError = getUploadFileFormatError(file, category);
    if (formatError) {
      setUploadFormatError(formatError);
      return;
    }

    setUploadFormatError("");
    await uploadHandler(file);
  }

  const uploadWarnings = Array.isArray(documentUploadWarnings)
    ? documentUploadWarnings.filter((warning) => typeof warning === "string" && warning.trim())
    : [];

  function dismiss(kind) {
    dismissUploadFeedback?.(kind);
  }

  const currentMonthInvoices = useMemo(() => {
    return invoices.filter((invoice) => invoice.due_date?.slice(0, 7) === month);
  }, [invoices, month]);

  const knownInvoiceCategoryNames = useMemo(() => {
    return invoiceCategories
      .map((category) => category?.name || category?.category || category)
      .map((value) => String(value || "").trim())
      .filter(Boolean);
  }, [invoiceCategories]);

  const historyEntries = useMemo(() => {
    const documentEntries = documents.map((document) => {
      const closureStatus = cashClosureStatusByDocument.get(String(document.id));
      const isCashDocument = isCashClosureDocument(document, closureStatus);
      const effectiveDate =
        ["bank", "cash", "cash_closure"].includes(document.section)
          ? document.effective_date
          : null;

      return {
        id: `document-${document.id}`,
        kind: "document",
        tab: isCashDocument ? "cash" : document.section === "bank" ? "bank" : "other",
        title: document.original_filename,
        subtitle:
          document.section === "bank"
            ? "Movimenti bancari"
            : isCashDocument
              ? "Chiusura di cassa"
              : document.category,
        typeLabel: document.document_type,
        dateValue: effectiveDate || document.created_at,
        dateKind: effectiveDate ? HISTORY_DATE_KIND_CIVIL : HISTORY_DATE_KIND_TIMESTAMP,
        dateLabel:
          document.section === "bank" && effectiveDate
            ? formatBankTransactionDate(effectiveDate, document.effective_date_end)
            : formatHistoryEntryDate(
                effectiveDate || document.created_at,
                effectiveDate ? HISTORY_DATE_KIND_CIVIL : HISTORY_DATE_KIND_TIMESTAMP
              ),
        statusLabel:
          document.bank_import_status === "pending"
            ? "Da correggere"
            : getDocumentArchiveStatus(document.status, closureStatus),
        raw: document,
      };
    });

    const invoiceEntries = currentMonthInvoices.map((invoice) => ({
      id: `invoice-${invoice.id}`,
      kind: "invoice",
      tab: "invoices",
      title: getInvoiceCustomerName(invoice),
      detailLabel: getInvoiceNumberDisplay(invoice.invoice_number)
        ? `N. ${getInvoiceNumberDisplay(invoice.invoice_number)}`
        : "Fattura fornitore",
      subtitle: formatInvoiceCategory(invoice, knownInvoiceCategoryNames),
      typeLabel: "FATTURA",
      dateValue: invoice.issue_date,
      dateKind: HISTORY_DATE_KIND_CIVIL,
      dateLabel: formatHistoryEntryDate(invoice.issue_date, HISTORY_DATE_KIND_CIVIL),
      statusLabel: invoice.status === "paid" ? "Pagata" : invoice.status === "pending" ? "Da pagare" : invoice.status,
      raw: invoice,
    }));

    return [...documentEntries, ...invoiceEntries].sort(compareHistoryEntriesDesc);
  }, [documents, currentMonthInvoices, knownInvoiceCategoryNames, cashClosureStatusByDocument]);

  const availableArchiveStatuses = useMemo(
    () => [...new Set(
      historyEntries
        .filter((entry) =>
          archiveCategory === "all" || entry.tab === archiveCategory
        )
        .map((entry) => entry.statusLabel)
    )],
    [historyEntries, archiveCategory]
  );
  const selectedArchiveStatus = availableArchiveStatuses.includes(archiveStatus)
    ? archiveStatus
    : "all";

  const filteredHistoryEntries = useMemo(
    () => filterUploadHistory(historyEntries, {
      query: archiveSearch,
      category: archiveCategory,
      status: selectedArchiveStatus,
    }),
    [historyEntries, archiveSearch, archiveCategory, selectedArchiveStatus]
  );

  const hasPreviewablePdf = canReadBankDocuments &&
    filteredHistoryEntries.some(entry =>
      entry.kind === "document" &&
      entry.raw.section === "bank" &&
      /[.]pdf$/i.test(getDocumentFileUrl(entry.raw) || "")
    );

  useEffect(() => {
    if (!api || !hasPreviewablePdf) return;

    const warmUp = () => {
      preparePdfWorker(api).catch(() => {});
    };

    if (
      typeof window.requestIdleCallback === "function" &&
      typeof window.cancelIdleCallback === "function"
    ) {
      const id = window.requestIdleCallback(warmUp, {
        timeout: 1500
      });

      return () => window.cancelIdleCallback(id);
    }

    const timer = window.setTimeout(warmUp, 250);
    return () => window.clearTimeout(timer);
  }, [api, hasPreviewablePdf]);

  const showDeletingDocument = useDelayedLoading(deletingDocument);
  const showUploadLoading = useDelayedLoading(
    uploading || documentUploading
  );

  const historyPageSize = 10;
  const historyPagination = paginateUploadHistory(
    filteredHistoryEntries,
    historyPage,
    historyPageSize
  );
  const {
    currentPage: currentHistoryPage,
    pageCount: historyPageCount,
    startIndex: historyStart,
    entries: paginatedHistoryEntries,
  } = historyPagination;

  useEffect(() => {
    setHistoryPage(1);
  }, [month, archiveSearch, archiveCategory, archiveStatus]);

  useEffect(() => {
    if (historyPage !== currentHistoryPage) setHistoryPage(currentHistoryPage);
  }, [historyPage, currentHistoryPage]);

function openHistoryEntry(entry) {
  if (entry.kind === "invoice") {
    const invoice = entry.raw;
    if (
      !invoice.file_url &&
      !invoice.document_url &&
      !invoice.document_path &&
      !invoice.url
    ) {
      setSelectedInvoiceWithoutDocument(invoice);
      return;
    }
    navigate("/invoices");
    return;
  }

  setReadyArchiveDocument(null);
  setSelectedOtherDocument(entry.raw);
}

async function deleteHistoryEntry(entry) {
  if (!canDeleteHistoryEntry(entry)) return;

  if (entry.kind === "invoice") {
    if (!handleDeleteInvoice) return;
    const invoiceNumber = entry.raw.invoice_number?.trim() || "non indicato";
    const supplier = entry.raw.supplier?.trim();
    const supplierLabel = supplier ? ` Fornitore: ${supplier}.` : "";
    if (
      !window.confirm(
        `Vuoi eliminare definitivamente la fattura n. ${invoiceNumber}?${supplierLabel}`
      )
    ) {
      return;
    }
    await handleDeleteInvoice(entry.raw.id);
    return;
  }

  setDocumentToDelete(entry.raw);
}

async function confirmDeleteDocument() {
  if (!documentToDelete || !handleDeleteDocument || deletingDocument) return;
  if (!canDeleteHistoryEntry({ kind: "document", raw: documentToDelete })) {
    setDocumentToDelete(null);
    return;
  }

  try {
    setDeletingDocument(true);
    const deleted = await handleDeleteDocument(documentToDelete.id);
    if (deleted) setDocumentToDelete(null);
  } finally {
    setDeletingDocument(false);
  }
}

  async function uploadInvoiceAndGoToInvoices(file) {
    if (!file || !handleInvoiceDocumentUpload) return;

    try {
      setLocalDocumentMessage("");
      await handleInvoiceDocumentUpload(file);
      navigate("/invoices");
    } catch (err) {
      console.error(err);
      setLocalDocumentMessage("Errore durante il caricamento della fattura.");
    }
  }

  async function handleCashDocument(file) {
  if (!file) return;

  setCashUploadError("");
  setOtherUploadError("");
  clearDocumentMessages?.();

  if (isOversizedNonImage(file)) {
    setCashUploadError(
      `Il PDF è troppo grande (${(file.size / 1024 / 1024).toFixed(1)} MB). Va compresso prima di caricarlo.`
    );
    return;
  }

const uploaded = await handleGenericDocumentUpload(file, "cash");
if (uploaded) setArchiveCategory("cash");
}

async function handleOtherDocument(file) {
  if (!file) return;

  setCashUploadError("");
  setOtherUploadError("");
  clearDocumentMessages?.();

  if (isOversizedNonImage(file)) {
    setOtherUploadError(
      `Il PDF è troppo grande (${(file.size / 1024 / 1024).toFixed(1)} MB). Va compresso prima di caricarlo.`
    );
    return;
  }

const uploaded = await handleGenericDocumentUpload(file, "other");
if (uploaded) setArchiveCategory("other");
}

  return (
    <main className="main upload-page upload-redesign">
      <header className="upload-redesign-heading">
        <h1 className="upload-page-title">Carica documenti</h1>
      </header>

      {canUploadCash ? (
        <section className="upload-daily-panel" aria-labelledby="daily-cash-title">
          <div className="upload-daily-copy">
            <p className="upload-eyebrow">Operazione quotidiana</p>
            <h2 id="daily-cash-title">Cassa giornaliera</h2>
            <p>Carica il riepilogo di fine giornata.</p>
          </div>

          <input
            ref={cashClosureInputRef}
            id="daily-cash-upload-input"
            className="upload-redesign-file-input"
            aria-hidden="true"
            tabIndex={-1}
            type="file"
            accept={getUploadFileAccept("daily-cash")}
            onChange={async (event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) {
                await handleValidatedUpload(file, "daily-cash", handleCashDocument);
              }
            }}
          />
          <div className="upload-daily-actions">
            <button
              type="button"
              className="upload-button-primary"
              onClick={() => cashClosureInputRef.current?.click()}
            >
              Carica chiusura
            </button>
            <CameraCapture
              className="upload-button-secondary"
              label="Scatta foto chiusura di cassa"
              buttonText="Scatta foto"
              onCapture={(file) => handleValidatedUpload(file, "daily-cash", handleCashDocument)}
            />
          </div>
        </section>
      ) : null}

      {availableUploadCategories.length > 0 ? (
        <section className="upload-other-panel" aria-labelledby="other-upload-title">
          <h2 id="other-upload-title">Carica altri documenti</h2>
          <div className="upload-category-tabs" role="tablist" aria-label="Tipo di documento">
            {availableUploadCategories.map((category) => (
              <button
                key={category.id}
                id={`upload-tab-${category.id}`}
                type="button"
                role="tab"
                aria-selected={selectedUploadCategory === category.id}
                aria-controls="upload-category-panel"
                tabIndex={selectedUploadCategory === category.id ? 0 : -1}
                className="upload-category-tab"
                onClick={() => setActiveUploadCategory(category.id)}
                onKeyDown={(event) => {
                  const tabs = Array.from(
                    event.currentTarget.parentElement.querySelectorAll('[role="tab"]')
                  );
                  const currentIndex = tabs.indexOf(event.currentTarget);
                  let nextIndex;

                  if (event.key === "ArrowRight") {
                    nextIndex = (currentIndex + 1) % tabs.length;
                  } else if (event.key === "ArrowLeft") {
                    nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
                  } else if (event.key === "Home") {
                    nextIndex = 0;
                  } else if (event.key === "End") {
                    nextIndex = tabs.length - 1;
                  } else {
                    return;
                  }

                  event.preventDefault();
                  tabs[nextIndex]?.focus();
                  tabs[nextIndex]?.click();
                }}
              >
                {category.label}
              </button>
            ))}
          </div>

          <div
            id="upload-category-panel"
            className="upload-category-panel"
            role="tabpanel"
            aria-labelledby={`upload-tab-${selectedUploadCategory}`}
            tabIndex={0}
          >
            {selectedUploadCategory === "invoices" ? (
              <>
                <div>

                </div>
                <input
                  ref={invoiceInputRef}
                  id="invoice-upload-input"
                  className="upload-redesign-file-input"
                  aria-hidden="true"
                  tabIndex={-1}
                  type="file"
                  accept={getUploadFileAccept("invoices")}
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    event.target.value = "";
                    if (file) {
                      handleValidatedUpload(file, "invoices", uploadInvoiceAndGoToInvoices);
                    }
                  }}
                />
                <div className="upload-category-actions">
                  <button
                    type="button"
                    className="upload-button-primary"
                    onClick={() => invoiceInputRef.current?.click()}
                  >
                    Seleziona file
                  </button>
                  <CameraCapture
                    className="upload-button-secondary"
                    label="Scatta foto fattura"
                    buttonText="Scatta foto"
                    onCapture={(file) => handleValidatedUpload(file, "invoices", uploadInvoiceAndGoToInvoices)}
                  />
                </div>
              </>
            ) : null}

            {selectedUploadCategory === "bank" ? (
              <>
                <div>

                </div>
                <input
                  ref={bankInputRef}
                  id="bank-upload-input"
                  className="upload-redesign-file-input"
                  aria-hidden="true"
                  tabIndex={-1}
                  type="file"
                  accept={getUploadFileAccept("bank")}
                  onChange={async (event) => {
                    const file = event.target.files?.[0];
                    event.target.value = "";
                    if (!file) return;
                    await handleValidatedUpload(file, "bank", async (selectedFile) => {
                      setArchiveCategory("bank");
                      setArchiveStatus("all");
                      setHistoryPage(1);

                      if (/\.pdf$/i.test(selectedFile.name)) {
                        const id = await handleBankPdfUpload(selectedFile);
                        if (id != null) {
                          navigate(`/bank-imports/review/${id}`);
                        }
                      } else {
                        await handleUpload(selectedFile, "bank");
                      }
                    });
                  }}
                />
                <div className="upload-category-actions">
                  <button
                    type="button"
                    className="upload-button-primary"
                    onClick={() => bankInputRef.current?.click()}
                  >
                    Seleziona file
                  </button>
                  <CameraCapture
                    className="upload-button-secondary"
                    label="Scatta foto movimenti bancari"
                    buttonText="Scatta foto"
                    onCapture={(file) => handleValidatedUpload(file, "bank", async (selectedFile) => {
                      setArchiveCategory("bank");
                      setArchiveStatus("all");
                      setHistoryPage(1);

                      if (/\.pdf$/i.test(selectedFile.name)) {
                        const id = await handleBankPdfUpload(selectedFile);
                        if (id != null) {
                          navigate(`/bank-imports/review/${id}`);
                        }
                      } else {
                        await handleUpload(selectedFile, "bank");
                      }
                    })}
                  />
                </div>
              </>
            ) : null}

            {selectedUploadCategory === "cash-ledger" ? (
              <>
                <div>

                </div>
                <input
                  ref={cashLedgerInputRef}
                  id="cash-document-upload-input"
                  className="upload-redesign-file-input"
                  aria-hidden="true"
                  tabIndex={-1}
                  type="file"
                  accept={getUploadFileAccept("cash-ledger")}
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    event.target.value = "";
                    if (file) {
                      handleValidatedUpload(file, "cash-ledger", handleCashDocument);
                    }
                  }}
                />
                <div className="upload-category-actions">
                  <button
                    type="button"
                    className="upload-button-primary"
                    onClick={() => cashLedgerInputRef.current?.click()}
                  >
                    Seleziona file
                  </button>
                  <CameraCapture
                    className="upload-button-secondary"
                    label="Scatta foto pagamenti in contanti"
                    buttonText="Scatta foto"
                    onCapture={(file) => handleValidatedUpload(file, "cash-ledger", handleCashDocument)}
                  />
                </div>
              </>
            ) : null}

            {selectedUploadCategory === "other" ? (
              <>
                <div>
                  <p>Il documento verrà classificato automaticamente.</p>
                </div>
                <input
                  ref={otherDocumentInputRef}
                  id="other-document-upload-input"
                  className="upload-redesign-file-input"
                  aria-hidden="true"
                  tabIndex={-1}
                  type="file"
                  accept={getUploadFileAccept("other")}
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    event.target.value = "";
                    if (file) {
                      handleValidatedUpload(file, "other", handleOtherDocument);
                    }
                  }}
                />
                <div className="upload-category-actions">
                  <button
                    type="button"
                    className="upload-button-primary"
                    onClick={() => otherDocumentInputRef.current?.click()}
                  >
                    Seleziona file
                  </button>
                  <CameraCapture
                    className="upload-button-secondary"
                    label="Scatta foto altro documento"
                    buttonText="Scatta foto"
                    onCapture={(file) => handleValidatedUpload(file, "other", handleOtherDocument)}
                  />
                </div>
              </>
            ) : null}
          </div>
        </section>
      ) : null}

      {(showUploadLoading || uploadMessage || uploadError || uploadFormatError ||
        documentUploadMessage || uploadWarnings.length > 0 || documentUploadError ||
        documentDeleteError || cashUploadError || otherUploadError || localDocumentMessage) ? (
        <section className="upload-feedback-area" aria-label="Esito dei caricamenti">
          {showUploadLoading ? (
            <p className="upload-feedback">Caricamento in corso...</p>
          ) : null}
          {uploadMessage ? (
            <AlertBanner variant={uploadMessageVariant} onClose={() => dismiss("uploadMessage")}>
              {formatUploadMessage(uploadMessage)}
            </AlertBanner>
          ) : null}
          {uploadError ? (
            <AlertBanner
              variant={uploadError.variant}
              title={uploadError.title}
              onClose={() => dismiss("uploadError")}
            >
              {uploadError.message}
            </AlertBanner>
          ) : null}
          {uploadFormatError ? (
            <AlertBanner
              variant="error"
              title="Formato file non supportato"
              onClose={() => setUploadFormatError("")}
            >
              {uploadFormatError}
            </AlertBanner>
          ) : null}
          {documentUploadMessage ? (
            <AlertBanner variant="success" onClose={() => dismiss("documentMessage")}>
              {documentUploadMessage}
            </AlertBanner>
          ) : null}
          {uploadWarnings.length > 0 ? (
            <AlertBanner
              variant="warning"
              title="Controlla i dati letti"
              onClose={() => dismiss("documentWarnings")}
            >
              {uploadWarnings.map((warning) => <div key={warning}>{warning}</div>)}
            </AlertBanner>
          ) : null}
          {documentUploadError ? (
            <AlertBanner
              variant={documentUploadError.variant}
              title={documentUploadError.title}
              onClose={() => dismiss("documentError")}
            >
              {documentUploadError.message}
            </AlertBanner>
          ) : null}
          {documentDeleteError ? (
            <AlertBanner
              variant="error"
              title="Eliminazione non riuscita"
              onClose={() => dismiss("documentDeleteError")}
            >
              {documentDeleteError}
            </AlertBanner>
          ) : null}
          {cashUploadError ? (
            <AlertBanner
              variant="error"
              onClose={() => setCashUploadError("")}
            >
              {cashUploadError}
            </AlertBanner>
          ) : null}
          {otherUploadError ? (
            <AlertBanner variant="error" onClose={() => setOtherUploadError("")}>
              {otherUploadError}
            </AlertBanner>
          ) : null}
          {localDocumentMessage ? (
            <AlertBanner variant="error" title="Caricamento non riuscito" onClose={() => setLocalDocumentMessage("")}>
              {localDocumentMessage}
            </AlertBanner>
          ) : null}
        </section>
      ) : null}

      <section className="upload-archive" aria-labelledby="upload-archive-title">
        <header className="upload-archive-header">
          <h2 id="upload-archive-title">Archivio documenti</h2>
          <p aria-live="polite">{formatUploadHistoryCount(filteredHistoryEntries.length)}</p>
        </header>

        <div className="upload-archive-filters">
          <label className="upload-archive-search">
            <span>Cerca nell’archivio</span>
            <input
              id="upload-archive-search"
              name="upload-archive-search"
              type="search"
              value={archiveSearch}
              placeholder="Documento, fornitore o numero fattura"
              onChange={(event) => setArchiveSearch(event.target.value)}
            />
          </label>
          <CustomSelect
            id="upload-archive-category"
            label="Categoria"
            value={archiveCategory}
            options={[
              { value: "all", label: "Tutte le categorie" },
              { value: "invoices", label: "Fatture fornitori" },
              { value: "cash", label: "Chiusure di cassa" },
              { value: "bank", label: "Movimenti bancari" },
              { value: "other", label: "Altri documenti" },
            ]}
            onChange={(value) => {
              setArchiveCategory(value);
              setArchiveStatus("all");
              setHistoryPage(1);
            }}
          />
          <CustomSelect
            id="upload-archive-status"
            label="Stato"
            value={selectedArchiveStatus}
            options={[
              { value: "all", label: "Tutti gli stati" },
              ...availableArchiveStatuses.map((status) => ({
                value: status,
                label: status,
              })),
            ]}
            onChange={(value) => {
              setArchiveStatus(value);
              setHistoryPage(1);
            }}
          />
        </div>

        {filteredHistoryEntries.length > 0 ? (
          <div className="upload-archive-table-wrap">
            <table className="upload-archive-table">
              <thead>
                <tr>
                  <th scope="col">Documento</th>
                  <th scope="col">Categoria</th>
                  <th scope="col">Data</th>
                  <th scope="col">Stato</th>
                  <th scope="col">Azioni</th>
                </tr>
              </thead>
              <tbody>
                {paginatedHistoryEntries.map((entry) => (
                  <tr key={entry.id}>
                    <td data-label="Documento" className="upload-archive-document">
                      <strong>{entry.title}</strong>
                      {entry.detailLabel ? <span>{entry.detailLabel}</span> : null}
                    </td>
                    <td data-label="Categoria">{entry.subtitle || "-"}</td>
                    <td data-label="Data">{entry.dateLabel}</td>
                    <td data-label="Stato">
                      <span className={`upload-status-badge is-${getUploadStatusTone(entry.statusLabel)}`}>
                        {entry.statusLabel}
                      </span>
                    </td>
                    <td data-label="Azioni" className="upload-archive-actions">
                      <button
                        type="button"
                        className="upload-archive-action"
                        onClick={() => openHistoryEntry(entry)}
                        aria-label={entry.kind === "invoice" ? "Apri fattura" : `Visualizza ${entry.title}`}
                        title="Visualizza"
                      >
                <svg width="16" height="16" viewBox="0 0 24 24"
                  fill="none" stroke="currentColor" strokeWidth="1.7"
                  strokeLinecap="round" strokeLinejoin="round"
                  aria-hidden="true">
                  <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/>
                  <circle cx="12" cy="12" r="3"/>
                </svg>

              </button>
                      {canCorrectBankEntry(entry) ? (
                        <button
                          type="button"
                          className="upload-archive-action"
                          aria-label="Correggi movimenti bancari"
                          title="Correggi movimenti bancari"
                          onClick={() => navigate(
                            `/bank-imports/review/${entry.raw.bank_import_draft_id}`
                          )}
                        >
                          <svg width="16" height="16" viewBox="0 0 24 24"
                            fill="none" stroke="currentColor" strokeWidth="1.7"
                            strokeLinecap="round" strokeLinejoin="round"
                            aria-hidden="true">
                            <path d="M12 20h9M16 4l4 4M4 20l4-1L21 6l-4-4L4 15Z"/>
                          </svg>

                        </button>
                      ) : <span className="upload-archive-action-placeholder" aria-hidden="true" />}
                      {canDeleteHistoryEntry(entry) ? (
                        <button
                          type="button"
                          className="upload-archive-action is-destructive"
                          onClick={() => deleteHistoryEntry(entry)}
                          aria-label={entry.kind === "invoice" ? "Elimina fattura" : `Elimina ${entry.title}`}
                          title="Elimina"
                        >
                <svg width="16" height="16" viewBox="0 0 24 24"
                  fill="none" stroke="currentColor" strokeWidth="1.7"
                  strokeLinecap="round" strokeLinejoin="round"
                  aria-hidden="true">
                  <path d="M3 6h18M8 6V3h8v3M5 6l1 15h12l1-15M10 10v7M14 10v7"/>
                </svg>

              </button>
                      ) : <span className="upload-archive-action-placeholder" aria-hidden="true" />}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="upload-archive-empty">Nessun documento trovato per i filtri selezionati.</p>
        )}

        {historyPageCount > 1 ? (
          <nav className="upload-archive-pagination" aria-label="Paginazione archivio documenti">
            <span>
              {historyStart + 1}–{Math.min(historyStart + historyPageSize, filteredHistoryEntries.length)} di {filteredHistoryEntries.length}
            </span>
            <div>
              <button
                type="button"
                disabled={currentHistoryPage === 1}
                onClick={() => setHistoryPage(currentHistoryPage - 1)}
              >
                Precedente
              </button>
              <span aria-live="polite">{currentHistoryPage} / {historyPageCount}</span>
              <button
                type="button"
                disabled={currentHistoryPage === historyPageCount}
                onClick={() => setHistoryPage(currentHistoryPage + 1)}
              >
                Successiva
              </button>
            </div>
          </nav>
        ) : null}
      </section>

      {selectedOtherDocument ? (
        useSharedArchiveViewer ? (
          <CashDocumentViewer
            key={selectedOtherDocument.id}
            fileUrl={archiveViewerUrl}
            autoOpen
            onDismiss={() => setSelectedOtherDocument(null)}
          />
        ) : (
          <div
            className="invoice-preview-backdrop"
            hidden={!archivePreviewReady}
            style={!archivePreviewReady ? { display: "none" } : undefined}
          >
            <div
              className="invoice-preview-modal only-document archive-document-modal"
              ref={documentPreviewRef}
              role="dialog"
              aria-modal="true"
              aria-label="Anteprima documento"
            >
              <button
                type="button"
                className="invoice-preview-floating-close"
                aria-label="Chiudi documento"
                onClick={() => setSelectedOtherDocument(null)}
              >
                ×
              </button>

              <div className="invoice-preview-body invoice-preview-body-only-document">
                <div className="invoice-preview-document full">
                  <DocumentPreview
                    key={selectedOtherDocument.id}
                    document={selectedOtherDocument}
                    onReady={() =>
                      setReadyArchiveDocument(selectedOtherDocument.id)
                    }
                  />
                </div>
              </div>
            </div>
          </div>
        )
      ) : null}

      {selectedInvoiceWithoutDocument ? (
        <div
          className="invoice-preview-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              setSelectedInvoiceWithoutDocument(null);
            }
          }}
        >
          <section
            className="invoice-preview-modal only-document"
            ref={invoiceWithoutDocumentPreviewRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="manual-invoice-document-title"
          >
            <button
              type="button"
              className="invoice-preview-floating-close"
              aria-label="Chiudi"
              onClick={() => setSelectedInvoiceWithoutDocument(null)}
            >
              ×
            </button>
            <div className="invoice-preview-empty">
              <h3 id="manual-invoice-document-title">
                Documento non disponibile
              </h3>
              <p>
                Questa fattura è stata inserita manualmente
                e non ha un documento allegato.
              </p>
            </div>
          </section>
        </div>
      ) : null}

      {documentToDelete ? (
        <div className="invoice-delete-backdrop">
          <section
            className="invoice-delete-modal upload-delete-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="document-delete-confirm-title"
          >
            <header className="invoice-delete-header">
              <h2 id="document-delete-confirm-title">
                Elimina documento
              </h2>
              <button
                type="button"
                className="invoice-delete-close"
                aria-label="Chiudi"
                disabled={deletingDocument}
                onClick={() => setDocumentToDelete(null)}
              >
                ×
              </button>
            </header>

            <div className="invoice-delete-summary">
              <small>Documento</small>
              <strong style={{ overflowWrap: "anywhere" }}>
                {documentToDelete.original_filename}
              </strong>
            </div>

            <p className="invoice-delete-warning">
              {documentToDelete.section === "bank" &&
              !isCashClosureDocument(documentToDelete) ? (
                <>
                  Il documento sarà rimosso dall'archivio.
                  I movimenti bancari già importati saranno conservati.
                </>
              ) : (
                <>
                  Il documento sarà eliminato definitivamente.
                  Questa operazione non può essere annullata.
                </>
              )}
            </p>
            {documentDeleteError ? (
              <p className="upload-feedback error" role="alert">
                {documentDeleteError}
              </p>
            ) : null}
            <div className="invoice-delete-confirm-actions">
              <button
                type="button"
                onClick={() => setDocumentToDelete(null)}
                disabled={deletingDocument}
              >
                Annulla
              </button>
              <button
                type="button"
                className="invoice-delete-confirm-button"
                onClick={confirmDeleteDocument}
                disabled={deletingDocument || !handleDeleteDocument}
              >
                {showDeletingDocument
                  ? "Eliminazione..."
                  : documentToDelete.section === "bank" &&
                    !isCashClosureDocument(documentToDelete)
                    ? "Elimina"
                    : "Elimina definitivamente"}
              </button>
            </div>
          </section>
        </div>
      ) : null}
    </main>
  );
}
