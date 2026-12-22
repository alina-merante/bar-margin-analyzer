import { useDelayedLoading } from "../components/useDelayedLoading";
import { bankImportSuccessMessage } from "../numberWords.js";
import CashDocumentViewer from "../components/CashDocumentViewer";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useTenantApi } from "../ApiContext";
import { createBankImportApi } from "../bankImportApi.js";
import {
  bankBalanceAnomalies,
  bankConfirmationBlockers,
  buildBankConfirmation,
} from "../bankImportReview.js";
import BankMovementTable from "../components/BankMovementTable.jsx";
import BankMovementEditor from "../components/BankMovementEditor.jsx";


export default function BankImportReviewPage(props) {
  const { draftId } = useParams();
  return <BankImportReviewContent key={draftId} {...props} />;
}

function BankImportReviewContent({
  canEdit = false,
  canReview = false,
  onConfirmed,
  onDiscarded,
}) {
  const { draftId } = useParams();
  const tenantApi = useTenantApi();
  const api = useMemo(
    () => createBankImportApi(tenantApi.fetch),
    [tenantApi]
  );

  const [draft, setDraft] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editor, setEditor] = useState(null);
  const [deleteRow, setDeleteRow] = useState(null);
  const [preview, setPreview] = useState(false);
  const [overrideAcknowledged, setOverrideAcknowledged] = useState(false);
  const [overrideReason, setOverrideReason] = useState("");
  const [forcedRowIds, setForcedRowIds] = useState([]);
  const [discardOpen, setDiscardOpen] = useState(false);
  const [discardReason, setDiscardReason] = useState("");
  const [refreshRequired, setRefreshRequired] = useState(false);
  const operationLock = useRef(false);

  function resetConfirmation() {
    setOverrideAcknowledged(false);
    setOverrideReason("");
    setForcedRowIds([]);
  }

  useEffect(() => {
    let active = true;

    api.detail(draftId)
      .then(result => {
        if (active) setDraft(result);
      })
      .catch(err => {
        if (active) setError(err.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [api, draftId]);

  async function refresh() {
    if (operationLock.current) return;

    operationLock.current = true;
    setBusy(true);
    setError("");

    try {
      const result = await api.detail(draftId);
      setDraft(result);
      setRefreshRequired(false);
      setEditor(null);
      setDeleteRow(null);
      setDiscardOpen(false);
      resetConfirmation();
    } catch (err) {
      setError(err.message);
      setRefreshRequired(true);
    } finally {
      operationLock.current = false;
      setBusy(false);
    }
  }

  async function mutate(action, terminal = false) {
    if (operationLock.current || refreshRequired) return false;

    operationLock.current = true;
    setBusy(true);
    setError("");
    setNotice("");

    try {
      const result = await action();

      // Conserva subito lo stato restituito dalla modifica.
      setDraft(result);
      resetConfirmation();
      setEditor(null);
      setDeleteRow(null);
      setDiscardOpen(false);

      if (!terminal) {
        try {
          const updated = await api.detail(draftId);
          setDraft(updated);
          setRefreshRequired(false);
        } catch {
          setRefreshRequired(true);
          setError(
            "Modifica salvata. Aggiorna i dati prima di continuare."
          );
        }
      }

      return true;
    } catch (err) {
      setError(err.message || "Operazione non riuscita.");
      setRefreshRequired(true);
      resetConfirmation();
      return false;
    } finally {
      operationLock.current = false;
      setBusy(false);
    }
  }

  async function saveMovement(values) {
    const payload = { ...values, version: draft.version };

    await mutate(() =>
      editor.row
        ? api.updateRow(draft.id, editor.row.id, payload)
        : api.addRow(draft.id, payload)
    );
  }

  async function confirmImport() {
    let payload;

    try {
      payload = buildBankConfirmation(draft, {
        acknowledged: true,
        overrideAcknowledged,
        overrideReason,
        forcedRowIds,
      });
    } catch (err) {
      setError(err.message);
      return;
    }

    const success = await mutate(
      () => api.confirm(draft.id, payload),
      true
    );

    if (success) {
      try {
        await onConfirmed?.();
      } catch {
        setNotice(
          "Importazione confermata. Aggiorna le altre schermate."
        );
      }
    }
  }

  async function discardImport() {
    const success = await mutate(
      () => api.discard(
        draft.id,
        draft.version,
        discardReason.trim()
      ),
      true
    );

    if (success) {
      try {
        await onDiscarded?.();
      } catch {
        setNotice(
          "Documento scartato. Aggiorna lo storico."
        );
      }
    }
  }

  const showDraftLoading = useDelayedLoading(loading);

  if (loading) {
    return <main className="main">
      {showDraftLoading && <p role="status">Caricamento estratto conto...</p>}
    </main>;
  }

  if (!draft) {
    return <main className="main">
      <p role="alert">{error || "Documento non disponibile."}</p>
      <button disabled={busy} onClick={refresh}>Riprova</button>
      <Link to="/upload">Torna ai caricamenti</Link>
    </main>;
  }

  const pending = draft.status === "pending";
  const anomalies = bankBalanceAnomalies(draft);
  const blockers = bankConfirmationBlockers(draft);
  const disabled = busy || refreshRequired;

  const canConfirm =
    pending &&
    canReview &&
    !disabled &&
    !editor &&
    !deleteRow &&
    !discardOpen &&
    blockers.length === 0 &&
    (
      anomalies.length === 0 ||
      (overrideAcknowledged && overrideReason.trim())
    );

  const result = draft.confirmation_result;

  return (
    <main className="main bank-review-page">
      <Link to="/upload">← Torna ai caricamenti</Link>

      <section className="bank-review-heading">
        <div className="bank-heading-info">
          <h2>{pending ? "Correzione estratto conto" : "Estratto conto bancario"}</h2>
          <p>{draft.document.original_filename}</p>
        </div>

        <div className="bank-heading-actions">
          <button
            type="button"
            aria-expanded={preview}
            onClick={() => setPreview(value => !value)}
          >
            {preview ? "Chiudi documento" : "👁 Visualizza PDF"}
          </button>

          <span data-status={draft.status}>
            {{
              pending: "Da correggere",
              confirmed: "Confermato",
              discarded: "Scartato",
              failed: "Non elaborato",
            }[draft.status] ?? draft.status}
          </span>
        </div>
      </section>

      {preview && (
        <CashDocumentViewer
          fileUrl={draft.document.file_url}
          autoOpen
          onDismiss={() => setPreview(false)}
        />
      )}

      {error && <p role="alert" className="bank-review-warning">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      {refreshRequired && (
        <button disabled={busy} onClick={refresh}>
          Aggiorna dati
        </button>
      )}



      {pending && draft.extraction_metadata?.warnings?.length > 0 && (
        <div className="bank-extraction-notice">
          {draft.extraction_metadata.warnings
            .filter(warning =>
              typeof warning === "object" &&
              warning.severity !== "info" &&
              !/segno/i.test(warning.message || "")
            )
            .map((warning, index) => (
              <p key={index}>{warning.message || warning.code}</p>
            ))}
        </div>
      )}

      {editor && (
        <BankMovementEditor
          key={editor.row?.id ?? "new"}
          row={editor.row}
          busy={disabled}
          onSave={saveMovement}
          onCancel={() => setEditor(null)}
        />
      )}

      {deleteRow && (
        <section className="bank-movement-editor">
          <h3>Eliminare questo movimento?</h3>
          <p>{deleteRow.description}</p>
          <div className="bank-editor-actions">
            <button disabled={busy} onClick={() => setDeleteRow(null)}>
              Annulla
            </button>
            <button
              disabled={disabled}
              onClick={() => mutate(() =>
                api.deleteRow(draft.id, deleteRow.id, draft.version)
              )}
            >
              Elimina movimento
            </button>
          </div>
        </section>
      )}

      <BankMovementTable
        draft={draft}
        canEdit={canEdit}
        canReview={canReview}
        busy={disabled || !!editor || !!deleteRow || discardOpen}
        forcedRowIds={forcedRowIds}
        onForceChange={(id, checked) => {
                setForcedRowIds(previous =>
            checked
              ? [...new Set([...previous, id])]
              : previous.filter(value => value !== id)
          );
        }}
        onSignChange={(row, type) => {
          const amount = Math.abs(Number(row.amount));
          return mutate(() => api.updateRow(draft.id, row.id, {
            version: draft.version,
            amount: (type === "out" ? -amount : amount).toFixed(2),
            confirm_sign: true,
          }));
        }}
        onEdit={row => setEditor({ row })}
        onDelete={setDeleteRow}
        onAdd={() => setEditor({ row: null })}
      />

      {pending && canReview && (
        <section className="bank-confirmation">
          {blockers.length > 0 && (
            <ul className="bank-review-warning">
              {blockers.map(message => <li key={message}>{message}</li>)}
            </ul>
          )}



          {anomalies.length > 0 && (
            <div className="bank-review-warning">
              <label>
                <input
                  type="checkbox"
                  checked={overrideAcknowledged}
                  disabled={disabled}
                  onChange={event =>
                    setOverrideAcknowledged(event.target.checked)
                  }
                />
                Autorizzo le anomalie di quadratura
              </label>
              <label>
                Motivazione obbligatoria
                <textarea
                  maxLength={1000}
                  value={overrideReason}
                  disabled={disabled}
                  onChange={event => setOverrideReason(event.target.value)}
                />
              </label>
            </div>
          )}

          {discardOpen && (
            <div className="bank-discard-form">
              <label>
                Motivazione dello scarto
                <textarea
                  maxLength={1000}
                  value={discardReason}
                  disabled={disabled}
                  onChange={event => setDiscardReason(event.target.value)}
                />
              </label>
              <div className="bank-editor-actions">
                <button disabled={busy} onClick={() => setDiscardOpen(false)}>
                  Annulla
                </button>
                <button
                  disabled={disabled || !discardReason.trim()}
                  onClick={discardImport}
                >
                  Conferma scarto
                </button>
              </div>
            </div>
          )}

          <div className="bank-confirmation-actions">
            <button
              disabled={disabled || !!editor || !!deleteRow || discardOpen}
              onClick={() => {
                setDiscardReason("");
                setDiscardOpen(true);
              }}
            >
              Scarta documento
            </button>
            <button
              className="bank-confirm-button"
              disabled={!canConfirm}
              onClick={confirmImport}
            >
              Importa movimenti
            </button>
          </div>
        </section>
      )}

      {draft.status === "confirmed" && result && (
        <section
          role="status"
          className={
            result.skipped_rows > 0
              ? "bank-review-warning"
              : "bank-review-success"
          }
        >
          <p>
            {result.skipped_rows > 0
              ? result.imported_rows > 0
                ? "Importazione completata: nuovi movimenti aggiunti, quelli già presenti non sono stati duplicati."
                : "Tutti i movimenti sono già presenti. Nessun nuovo movimento aggiunto."
              : bankImportSuccessMessage(result.imported_rows ?? 0)}
          </p>
        </section>
      )}

      {draft.status === "discarded" && (
        <p role="status">
          Documento scartato. Il file originale rimane archiviato.
        </p>
      )}
    </main>
  );
}
