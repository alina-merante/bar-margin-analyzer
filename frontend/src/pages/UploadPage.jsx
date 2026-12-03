import CashDocumentViewer from "../components/CashDocumentViewer";
import { isOversizedNonImage } from "../documentUploadRules.js";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import AlertBanner from "../components/AlertBanner.jsx";
import CameraCapture from "../components/CameraCapture.jsx";
import { useProtectedFiles } from "../ApiContext";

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

      return `${importedCount} ${movementLabel} bancari ${importedLabel} correttamente.`;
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

// Componente React per gestire il caricamento e gli errori delle immagini
function DocumentPreview({ document }) {
  const [imageErrors, setImageErrors] = useState(new Set());
  const preview = useProtectedFiles([getDocumentPreviewUrl(document)]);
  const file = useProtectedFiles([getDocumentFileUrl(document)]);

  // Azzera gli errori quando il documento cambia
  useEffect(() => {
    setImageErrors(new Set());
  }, [document?.id]);

  if (!document) return null;

  const documentType = (document.document_type || "").toUpperCase();
  const fileUrl = file.urls[0];

  // Split preview URLs solo se esiste e non è vuota
  const previewUrls = preview.urls;

  if (preview.loading || file.loading) return <p>Caricamento documento...</p>;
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
          <div className="document-preview-unavailable">
            <div>📎</div>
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
      <div className="document-preview-unavailable">
        <div>📎</div>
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
          <div className="document-preview-unavailable">
            <div>📎</div>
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
      <div className="document-preview-unavailable">
        <div>📎</div>
        <h3>Anteprima non disponibile</h3>
        <p>Il file PDF è stato salvato, ma l'anteprima non è disponibile.</p>
      </div>
    );
  }

  // TXT/CSV - mostra come link al file originale
  if (documentType === "TXT" || documentType === "CSV") {
    if (fileUrl) {
      return (
        <div className="document-preview-text-link">
          <div>📄</div>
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
      <div className="document-preview-unavailable">
        <div>📄</div>
        <h3>Anteprima non disponibile</h3>
        <p>Il file di testo è stato salvato, ma non è più accessibile.</p>
      </div>
    );
  }

  // Fallback per formati non supportati
  return (
    <div className="document-preview-unavailable">
      <div>📎</div>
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
  uploading,
  uploadMessage,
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

  const permissions = new Set(activeBarPermissions);
  const hasPermission = (permission) =>
    isOwner || permissions.has(permission);

  const canViewCashClosures =
    hasPermission("cash_closures.view_own") ||
    hasPermission("cash_closures.view_all");

  const canUploadCash = hasPermission("cash_closures.upload");
  const canUploadInvoices = hasPermission("invoices.upload");
  const canUploadDocuments = hasPermission("documents.upload");

  const canDeleteHistoryEntry = (entry) => {
    if (entry.kind === "invoice") {
      return hasPermission("invoices.delete") && Boolean(handleDeleteInvoice);
    }

    const isCashDocument = ["cash", "cash_closure"].includes(entry.raw?.section);
    const requiredPermission = isCashDocument
      ? "cash_closures.delete"
      : "documents.delete";

    return hasPermission(requiredPermission) && Boolean(handleDeleteDocument);
  };

  const [activeHistoryTab, setActiveHistoryTab] = useState("all");
  const [historyPage, setHistoryPage] = useState(1);
  const [cashClosureFilter, setCashClosureFilter] = useState("month");
  const [selectedOtherDocument, setSelectedOtherDocument] = useState(null);
  const [selectedInvoiceWithoutDocument, setSelectedInvoiceWithoutDocument] = useState(null);
  const documentPreviewRef = useRef(null);
  const invoiceWithoutDocumentPreviewRef = useRef(null);
  const [documentToDelete, setDocumentToDelete] = useState(null);
  const [deletingDocument, setDeletingDocument] = useState(false);
  const [, setLocalDocumentMessage] = useState("");

  useEffect(() => {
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
  }, [selectedOtherDocument, selectedInvoiceWithoutDocument]);

  useEffect(() => {
    setSelectedOtherDocument(null);
    setSelectedInvoiceWithoutDocument(null);
  }, [activeHistoryTab]);

  const [cashUploadError, setCashUploadError] = useState("");
  const [otherUploadError, setOtherUploadError] = useState("");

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
      const effectiveDate =
        ["bank", "cash", "cash_closure"].includes(document.section)
          ? document.effective_date
          : null;

      return {
        id: `document-${document.id}`,
        kind: "document",
        tab: ["cash", "cash_closure"].includes(document.section) ? "cash" : document.section === "bank" ? "bank" : "other",
        title: document.original_filename,
        subtitle:
          document.section === "bank"
            ? "Movimenti bancari"
            : ["cash", "cash_closure"].includes(document.section)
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
        statusLabel: ({
          processed: "Elaborato",
          pending: "In attesa",
          processing: "In elaborazione",
          uploaded: "Caricato",
          approved: "Approvato",
          rejected: "Rifiutato",
          failed: "Elaborazione non riuscita",
          error: "Errore",
          annulled: "Annullato",
        })[document.status] || "Stato non disponibile",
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
  }, [documents, currentMonthInvoices, knownInvoiceCategoryNames]);

  const visibleHistoryEntries = useMemo(() => {
    if (activeHistoryTab === "all") return historyEntries;
    return historyEntries.filter((entry) => entry.tab === activeHistoryTab);
  }, [activeHistoryTab, historyEntries]);

  const historyPageSize = 10;
  const historyPageCount = Math.max(
    1, Math.ceil(visibleHistoryEntries.length / historyPageSize)
  );
  const currentHistoryPage = Math.min(historyPage, historyPageCount);
  const historyStart = (currentHistoryPage - 1) * historyPageSize;

  const paginatedHistoryEntries = visibleHistoryEntries.slice(
    historyStart, historyStart + historyPageSize
  );

  useEffect(() => {
    setHistoryPage(1);
  }, [activeHistoryTab, historyEntries]);

  useEffect(() => {
    setHistoryPage((page) => Math.min(page, historyPageCount));
  }, [historyPageCount]);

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
if (uploaded) setActiveHistoryTab("cash");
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
if (uploaded) setActiveHistoryTab("other");
}

  return (
    <main className="main upload-page">
      <section className="upload-hero">
        <h1 className="upload-page-title">Carica documenti</h1>

      </section>

      {(canUploadCash || canUploadDocuments) ? (
      <section className="upload-section">
        <div className="upload-section-label">Operazioni quotidiane</div>

        <div className="upload-primary-grid">
          {canUploadCash ? (
          <article className="upload-doc-card warm">
            <div className="upload-doc-head">
              <div className="upload-doc-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 3l3 2 4-2 4 2 3-2v18l-3-2-4 2-4-2-3 2zM9 9h6M9 13h6"/></svg></div>
              <div>
                <h2 className="upload-doc-title">Cassa giornaliera</h2>
                <p className="upload-doc-text">
                  Carica il riepilogo del registratore dopo la chiusura giornaliera.
                </p>
              </div>
            </div>

            <div className="upload-doc-tags">
              <span className="upload-doc-tag">PDF</span>
              <span className="upload-doc-tag">Immagine</span>
              <span className="upload-doc-tag">CSV/Excel</span>
              <span className="upload-doc-tag">TXT</span>
            </div>

            <input
              id="daily-cash-upload-input"
              type="file"
              accept=".csv,.xlsx,.xls,.txt,.pdf,.jpg,.jpeg,.png,.webp"
              hidden
              onClick={(event) => event.stopPropagation()}
              onChange={async (event) => {
                const file = event.target.files?.[0];
                event.target.value = "";

                if (!file) return;

                await handleCashDocument(file);
              }}
            />

            <div
              className="upload-dropzone"
              onClick={(event) => {
                event.stopPropagation();
                document.getElementById("daily-cash-upload-input")?.click();
              }}
            >
              <div className="upload-dropzone-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 16V3M7 8l5-5 5 5M3 16v5h18v-5"/></svg></div>
              <div className="upload-dropzone-title">Carica chiusura di cassa</div>
              <div className="upload-dropzone-sub">
                Seleziona un file
              </div>
            </div>
            <CameraCapture
              className="upload-camera-btn"
              label="Scatta foto chiusura di cassa"
              onCapture={handleCashDocument}
            />
          </article>
          ) : null}

          {canUploadDocuments ? (
          <article className="upload-doc-card cool">
            <div className="upload-doc-head">
              <div className="upload-doc-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 9l9-6 9 6H3zM5 10v8M10 10v8M14 10v8M19 10v8M3 21h18"/></svg></div>
              <div>
                <h2 className="upload-doc-title">Movimenti bancari</h2>
                <p className="upload-doc-text">
                  Carica gli estratti conto e i movimenti bancari.
                </p>
              </div>
            </div>

            <div className="upload-doc-tags">
              <span className="upload-doc-tag">PDF</span>
              <span className="upload-doc-tag">CSV</span>
              <span className="upload-doc-tag">Excel</span>
            </div>

            <label className="upload-dropzone">
              <input
                type="file"
                accept=".csv,.xlsx,.xls,.pdf"
                hidden
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  if (file) {
                    await handleUpload(file, "bank");
                    setActiveHistoryTab("bank");
                  }
                  e.target.value = "";
                }}
              />
              <div className="upload-dropzone-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 16V3M7 8l5-5 5 5M3 16v5h18v-5"/></svg></div>
              <div className="upload-dropzone-title">
                Carica movimenti bancari
              </div>
              <div className="upload-dropzone-sub">
                Seleziona un file
              </div>
            </label>
          </article>
          ) : null}
        </div>

        <div className="upload-feedback-area">
          {uploading || documentUploading ? (
            <p className="upload-feedback">Caricamento in corso...</p>
          ) : null}

          {uploadMessage ? (
            <AlertBanner variant="success" onClose={() => dismiss("uploadMessage")}>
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
              {uploadWarnings.map((warning) => (
                <div key={warning}>{warning}</div>
              ))}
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
              title="File troppo grande"
              onClose={() => setCashUploadError("")}
            >
              {cashUploadError}
            </AlertBanner>
          ) : null}

        </div>
      </section>
      ) : null}

      {(canUploadInvoices || canUploadCash || canUploadDocuments) ? (
      <section className="upload-section">
        <div className="upload-section-label">Documenti contabili</div>

        <div className="upload-secondary-grid">
          {canUploadInvoices ? (
          <article className="upload-mini-card">
            <div className="upload-mini-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 3l3 2 4-2 4 2 3-2v18l-3-2-4 2-4-2-3 2zM9 9h6M9 13h6"/></svg></div>
            <h3>Fatture fornitori</h3>
            <p>PDF · XML SDI · Immagini</p>

            <input
              id="invoice-upload-input"
              type="file"
              accept=".pdf,.jpg,.jpeg,.png,.xml,.webp,.heic,.heif"
              hidden
              onChange={(event) => {
                const file = event.target.files?.[0];

                if (file) {
                  uploadInvoiceAndGoToInvoices(file);
                }

                event.target.value = "";
              }}
            />

            <div
              className="upload-mini-box"
              onClick={(event) => {
                event.stopPropagation();
                document.getElementById("invoice-upload-input")?.click();
              }}
            >
              <div className="upload-mini-box-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 3h9l5 5v13H5zM14 3v6h5M8 13h8M8 17h8"/></svg></div>
              <div className="upload-mini-box-title">Carica fattura</div>
              <div className="upload-mini-box-sub">Seleziona un file</div>
            </div>
            <CameraCapture
              className="upload-camera-btn"
              label="Scatta foto fattura"
              onCapture={uploadInvoiceAndGoToInvoices}
            />
          </article>
          ) : null}

          {canUploadCash ? (
          <article className="upload-mini-card">
            <div className="upload-mini-icon green"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 3v18M12 8h4M12 12h4"/></svg></div>
            <h3>Pagamenti in contanti</h3>
            <p>Excel · CSV · PDF</p>

            <input
              id="cash-document-upload-input"
              type="file"
              accept=".csv,.xlsx,.xls,.pdf"
              hidden
              onChange={(event) => {
                const file = event.target.files?.[0];

                handleCashDocument(file);
                event.target.value = "";
              }}
            />

            <div
              className="upload-mini-box"
              onClick={(event) => {
                event.stopPropagation();
                document.getElementById("cash-document-upload-input")?.click();
              }}
            >
              <div className="upload-mini-box-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 3v18h18M8 17v-5M13 17V7M18 17V4"/></svg></div>
              <div className="upload-mini-box-title">Carica prima nota</div>
              <div className="upload-mini-box-sub">
                Registro entrate e uscite
              </div>
            </div>
          </article>
          ) : null}

          {canUploadDocuments ? (
          <article className="upload-mini-card">
            <div className="upload-mini-icon violet"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M8 13l7-7a4 4 0 0 1 6 6L10 23a6 6 0 0 1-8-8L13 4"/></svg></div>
            <h3>Altro documento</h3>
            <p>L'AI lo classifica automaticamente</p>

            <input
              id="other-document-upload-input"
              type="file"
              accept=".pdf,.jpg,.jpeg,.png,.csv,.xlsx,.xls,.xml,.txt,.webp"
              hidden
              onChange={(event) => {
                const file = event.target.files?.[0];

                handleOtherDocument(file);
                event.target.value = "";
              }}
            />

            <div
              className="upload-mini-box"
              onClick={(event) => {
                event.stopPropagation();
                document.getElementById("other-document-upload-input")?.click();
              }}
            >
              <div className="upload-mini-box-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 16V3M7 8l5-5 5 5M3 16v5h18v-5"/></svg></div>
              <div className="upload-mini-box-title">Carica documento</div>
              <div className="upload-mini-box-sub">
                Seleziona un file
              </div>
            </div>

            {otherUploadError ? (
              <AlertBanner
                variant="error"
                title="File troppo grande"
                onClose={() => setOtherUploadError("")}
              >
                {otherUploadError}
              </AlertBanner>
            ) : null}
          </article>
          ) : null}
        </div>
      </section>
      ) : null}

      <section className="upload-section">
        <div className="upload-history-card">
          <h2>Storico documenti caricati</h2>

          <div className="upload-history-tabs">
            <button
              type="button"
              className={`history-tab ${activeHistoryTab === "all" ? "active" : ""}`}
              onClick={() => setActiveHistoryTab("all")}
            >
              Tutti
            </button>

            <button
              type="button"
              className={`history-tab ${
                activeHistoryTab === "invoices" ? "active" : ""
              }`}
              onClick={() => {
                setActiveHistoryTab("invoices");
                //navigate("/invoices");
              }}
            >
              Fatture
            </button>

            <button
              type="button"
              className={`history-tab ${activeHistoryTab === "cash" ? "active" : ""}`}
              onClick={() => setActiveHistoryTab("cash")}
            >
              Cassa
            </button>

            <button
              type="button"
              className={`history-tab ${activeHistoryTab === "bank" ? "active" : ""}`}
              onClick={() => setActiveHistoryTab("bank")}
            >
              Banca
            </button>

            <button
              type="button"
              className={`history-tab ${activeHistoryTab === "other" ? "active" : ""}`}
              onClick={() => setActiveHistoryTab("other")}
            >
              Altro
            </button>
          </div>

          <div className="upload-history-count" aria-live="polite">
            {visibleHistoryEntries.length} {visibleHistoryEntries.length === 1 ? "documento" : "documenti"}
          </div>

          {visibleHistoryEntries.length ? (
            <div className="upload-history-table">
              <div className="upload-history-table-head other-docs-table">
                <div>Documento</div>
                <div>Categoria</div>
                <div>Data</div>
                <div>Stato</div>
                <div>Visualizza</div>
                <div>Elimina</div>
              </div>

              {paginatedHistoryEntries.map((entry) => (
                  <div
                    className="upload-history-table-row other-docs-table"
                    key={entry.id}
                  >
                    <div className="upload-history-name">
                      {entry.title}
                      {entry.detailLabel ? (
                        <div className="upload-history-meta">{entry.detailLabel}</div>
                      ) : null}
                    </div>
                    <div className="upload-history-category">
                      {entry.subtitle || "-"}
                    </div>
                    <div>{entry.dateLabel}</div>
                    <div
                      className="upload-history-status"
                      style={entry.statusLabel === "Stato non disponibile"
                        ? { color: "#78634f" }
                        : undefined}
                    >
                      {entry.statusLabel}
                    </div>

                    <div className="upload-history-action-cell">
                      <button
                        type="button"
                        className="upload-history-action view"
                        onClick={() => openHistoryEntry(entry)}
                        title={entry.kind === "invoice" ? "Apri fatture" : "Visualizza documento"}
                      >
                        Visualizza
                      </button>
                    </div>

                    <div className="upload-history-action-cell">
                      {canDeleteHistoryEntry(entry) ? (
                        <button
                          type="button"
                          className="upload-history-action delete"
                          onClick={() => deleteHistoryEntry(entry)}
                          title={entry.kind === "invoice" ? "Elimina fattura" : "Elimina documento"}
                        >
                          Elimina
                        </button>
                      ) : null}
                    </div>
                  </div>
              ))}
            </div>
          ) : (
            <div className="upload-history-empty">
              <div className="upload-history-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M8 13l7-7a4 4 0 0 1 6 6L10 23a6 6 0 0 1-8-8L13 4"/></svg></div>

              <div>
                <div className="upload-history-name">
                  Nessun documento disponibile
                </div>
                <div className="upload-history-meta">
                  Nessun risultato per il mese e il filtro selezionati.
                </div>
              </div>


            </div>
          )}

          {historyPageCount > 1 && (
            <nav className="upload-history-pagination"
                 aria-label="Paginazione documenti">
              <span>
                {historyStart + 1}–{Math.min(
                  historyStart + historyPageSize,
                  visibleHistoryEntries.length
                )} di {visibleHistoryEntries.length}
              </span>

              <div className="upload-history-page-controls">
                <button
                  type="button"
                  disabled={currentHistoryPage === 1}
                  onClick={() => setHistoryPage(currentHistoryPage - 1)}
                >
                  Precedente
                </button>

                <span aria-live="polite">
                  {currentHistoryPage} / {historyPageCount}
                </span>

                <button
                  type="button"
                  disabled={currentHistoryPage === historyPageCount}
                  onClick={() => setHistoryPage(currentHistoryPage + 1)}
                >
                  Successiva
                </button>
              </div>
            </nav>
          )}
        </div>
      </section>

      {selectedOtherDocument ? (
        <div className="invoice-preview-backdrop">
          <div className="invoice-preview-modal only-document" ref={documentPreviewRef}>
            <button
              type="button"
              className="invoice-preview-floating-close"
              onClick={() => setSelectedOtherDocument(null)}
            >
              ✕
            </button>

            <div className="invoice-preview-body invoice-preview-body-only-document">
              <div className="invoice-preview-document full">
                <DocumentPreview document={selectedOtherDocument} />
              </div>
            </div>
          </div>
        </div>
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
            className="document-info-modal"
            ref={invoiceWithoutDocumentPreviewRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="manual-invoice-document-title"
          >
            <h2 id="manual-invoice-document-title">Documento non disponibile</h2>
            <p>
              Questa fattura è stata inserita manualmente e non ha un file associato.
            </p>
            <div className="document-delete-confirm-actions">
              <button
                type="button"
                onClick={() => setSelectedInvoiceWithoutDocument(null)}
              >
                Chiudi
              </button>
            </div>
          </section>
        </div>
      ) : null}

      {documentToDelete ? (
        <div className="document-delete-confirm-backdrop">
          <section
            className="document-delete-confirm"
            role="dialog"
            aria-modal="true"
            aria-labelledby="document-delete-confirm-title"
          >
            <h2 id="document-delete-confirm-title">Eliminare il documento?</h2>
            <p>
              Il documento <strong>{documentToDelete.original_filename}</strong> sarà
              eliminato definitivamente. Questa operazione non può essere annullata.
            </p>
            {documentDeleteError ? (
              <p className="upload-feedback error" role="alert">
                {documentDeleteError}
              </p>
            ) : null}
            <div className="document-delete-confirm-actions">
              <button
                type="button"
                onClick={() => setDocumentToDelete(null)}
                disabled={deletingDocument}
              >
                Annulla
              </button>
              <button
                type="button"
                className="danger"
                onClick={confirmDeleteDocument}
                disabled={deletingDocument || !handleDeleteDocument}
              >
                {deletingDocument ? "Eliminazione..." : "Elimina definitivamente"}
              </button>
            </div>
          </section>
        </div>
      ) : null}
    </main>
  );
}
