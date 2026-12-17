import { useDelayedLoading } from "../components/useDelayedLoading";
import { useEffect, useState } from "react";
import { useTenantApi } from "../ApiContext";
import CashDocumentViewer from "../components/CashDocumentViewer";


function formatAmount(value) {
  if (value === null || value === undefined) return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return new Intl.NumberFormat("it-IT", {
    style: "currency",
    currency: "EUR",
    useGrouping: "always",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(number);
}

function formatDate(value) {
  if (!value) return "Data non disponibile";
  const date = new Date(`${value.slice(0, 10)}T12:00:00`);
  if (Number.isNaN(date.getTime())) return "Data non disponibile";
  return date.toLocaleDateString("it-IT", {
    day: "numeric",
    month: "long",
    year: "numeric",
  });
}

export default function CashClosureHistoryPage({
  month,
  activeBarId,
  onHistoryChanged,
}) {
  const api = useTenantApi();
  const [historyData, setHistoryData] = useState({});

  const [annulment, setAnnulment] = useState({
    id: null,
    contextKey: null,
    reason: "",
    busy: false,
    error: "",
  });

  const [filter, setFilter] = useState("history");
  const [page, setPage] = useState(1);
  const [expandedItems, setExpandedItems] = useState({});
  const [restoreBusy, setRestoreBusy] = useState(false);
  const [restoreError, setRestoreError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [refreshWarning, setRefreshWarning] = useState("");
  const key = `${activeBarId}:${month}:${filter}`;

  async function restoreClosure(item) {
    if (!item.can_restore || restoreBusy) return;

    setRestoreBusy(true);
    setRestoreError("");
    setRefreshWarning("");

    try {
      const response = await api.fetch(
        `/api/cash-closures/review/${item.id}/restore`,
        { method: "POST" }
      );

      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        throw new Error(
          typeof result.detail === "string"
            ? result.detail
            : "Ripristino non riuscito."
        );
      }

      setRefresh((value) => value + 1);

      try {
        await onHistoryChanged?.();
      } catch {
        setRefreshWarning(
          "Chiusura ripristinata. Ricarica la pagina per aggiornare tutti i dati."
        );
      }
    } catch (error) {
      setRestoreError(error.message);
    } finally {
      setRestoreBusy(false);
    }
  }

  async function confirmAnnulment() {
    const reason = annulment.reason.trim();

    if (
      !annulment.id ||
      annulment.contextKey !== key ||
      !reason ||
      annulment.busy
    ) return;

    setAnnulment((previous) => ({
      ...previous,
      busy: true,
      error: "",
    }));

    try {
      const response = await api.fetch(
        `/api/cash-closures/review/${annulment.id}/annul`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason }),
        }
      );

      if (!response.ok) {
        throw new Error(`Annullamento non riuscito (${response.status}).`);
      }

      setAnnulment({ id: null, contextKey: null, reason: "", busy: false, error: "" });
      setRefreshWarning("");
      setRefresh((value) => value + 1);

      try {
        await onHistoryChanged?.();
      } catch (refreshError) {
        console.error("Aggiornamento dopo annullamento:", refreshError);
        setRefreshWarning(
          "Chiusura annullata correttamente, ma non è stato possibile aggiornare tutti i dati. Ricarica la pagina."
        );
      }
    } catch (error) {
      setAnnulment((previous) => ({
        ...previous,
        busy: false,
        error: error.message || "Impossibile annullare la chiusura.",
      }));
    }
  }

  const countKey = `${activeBarId}:${month}`;

  useEffect(() => {
    let active = true;

    async function load(kind, endpoint) {
      let result;

      try {
        const response = await api.fetch(endpoint);

        if (!response.ok) {
          throw new Error(
            `Impossibile caricare lo storico (${response.status}).`
          );
        }

        const data = await response.json();

        if (!Array.isArray(data)) {
          throw new Error("Risposta dello storico non valida.");
        }

        result = {
          items: data,
          loading: false,
          error: "",
        };
      } catch (error) {
        result = {
          items: [],
          loading: false,
          error: error.message || "Errore nel caricamento dello storico.",
        };
      }

      if (active) {
        setHistoryData(previous => ({
          ...(previous.key === countKey &&
              previous.refresh === refresh &&
              previous.api === api ? previous : {}),
          key: countKey,
          refresh,
          api,
          [kind]: result,
        }));
      }
    }

    load(
      "history",
      `/api/cash-closures/history?month=${encodeURIComponent(month)}`
    );

    load("discarded", "/api/cash-closures/discarded");

    return () => {
      active = false;
    };
  }, [api, month, activeBarId, countKey, refresh]);

  const data =
    historyData.key === countKey &&
    historyData.refresh === refresh &&
    historyData.api === api
      ? historyData
      : {};

  const counts = {
    history: data.history && !data.history.error
      ? data.history.items.length : null,
    discarded: data.discarded && !data.discarded.error
      ? data.discarded.items.length : null,
  };

  const current = data[filter] || {
    items: [],
    loading: true,
    error: "",
  };

  const showAnnulmentBusy = useDelayedLoading(annulment.busy);
  const showHistoryLoading = useDelayedLoading(
    current.loading, api, `${activeBarId}:${month}:${filter}`
  );

  const pageSize = 10;
  const pageCount = Math.max(1, Math.ceil(current.items.length / pageSize));
  const currentPage = Math.min(page, pageCount);
  const visibleItems = current.items.slice(
    (currentPage - 1) * pageSize,
    currentPage * pageSize
  );

  useEffect(() => {
    setPage(1);
    setExpandedItems({});
  }, [key]);

  return (
    <main className="main cash-closure-history-page">
      <section className="upload-section">
        <div className="upload-history-card">
          <h1>Storico chiusure di cassa</h1>
          <p>Consulta le chiusure di cassa approvate, annullate e scartate.</p>

          <fieldset className="cash-review-filter cash-history-filter">
            <legend>Mostra chiusure</legend>
            <label>
              <input type="radio" name="cash-history-filter"
                     checked={filter === "history"}
                     disabled={restoreBusy || annulment.busy}
                     onChange={() => {
                       setRestoreError("");
                       setFilter("history");
                     }}/>
              Approvate e annullate
              {counts?.history != null ? ` (${counts.history})` : ""}
            </label>
            <label>
              <input type="radio" name="cash-history-filter"
                     checked={filter === "discarded"}
                     disabled={restoreBusy || annulment.busy}
                     onChange={() => {
                       setRestoreError("");
                       setFilter("discarded");
                     }}/>
              Scartate
              {counts?.discarded != null ? ` (${counts.discarded})` : ""}
            </label>
          </fieldset>

          {filter === "discarded" && (
            <p className="cash-history-description">
              Chiusure scartate di tutti i mesi, escluse dalla contabilizzazione.
            </p>
          )}

          {restoreError && <p role="alert">{restoreError}</p>}

          {refreshWarning && (
            <p role="alert">{refreshWarning}</p>
          )}

          {showHistoryLoading && (
            <p role="status">Caricamento dello storico...</p>
          )}

          {current.error && (
            <div className="cash-history-error">
              <p role="alert">{current.error}</p>
              <button
                type="button"
                onClick={() => {
                  setRefresh((value) => value + 1);
                }}
              >
                Riprova caricamento
              </button>
            </div>
          )}

          {!current.loading && !current.error && current.items.length === 0 && (
            <p>{filter === "discarded"
              ? "Nessuna chiusura scartata."
              : "Nessuna chiusura presente nel mese selezionato."}</p>
          )}

          {!current.loading && !current.error && current.items.length > 0 && (
            <div className="cash-history-list">
              {visibleItems.map((item) => {
                const status = item.status === "annulled"
                  ? "Annullata"
                  : item.status === "rejected"
                    ? "Scartata"
                    : "Approvata";

                const title = item.date
                  ? `Chiusura ${/^(1|8|11)\s/.test(formatDate(item.date)) ? "dell’" : "del "}${formatDate(item.date)}`
                  : "Chiusura senza data";

                const expanded = Boolean(
                  expandedItems[item.id] ||
                  (annulment.id === item.id && annulment.contextKey === key)
                );

                return (
                <article
                  className={`cash-history-item is-${item.status}${expanded ? " is-expanded" : ""}`}
                  key={item.id}
                >
                  <button
                    type="button"
                    className="cash-history-mobile-summary"
                    aria-expanded={expanded}
                    onClick={() => setExpandedItems((previous) => ({
                      ...previous,
                      [item.id]: !expanded,
                    }))}
                  >
                    <span className="cash-history-title-row">
                      <strong>{title}</strong>
                      <span className="cash-history-status">{status}</span>
                    </span>
                    <span className="cash-history-summary-bottom">
                      <strong>{formatAmount(item.total_amount)}</strong>
                      <span aria-hidden="true">{expanded ? "⌃" : "⌄"}</span>
                    </span>
                  </button>

                  <div className="cash-history-details">
                  <header className="cash-history-heading">
                    <div className="cash-history-title-row">
                      <h2>{title}</h2>
                      <span className="cash-history-status">{status}</span>
                    </div>

                  </header>

                  {item.document?.file_url && (
                    <div className="cash-history-document">
                      <CashDocumentViewer fileUrl={item.document.file_url} />
                    </div>
                  )}

                  <div className="cash-history-amounts">
                    <p><strong>Totale</strong>{formatAmount(item.total_amount)}</p>
                    <p><strong>Contanti</strong>{formatAmount(item.cash_amount)}</p>
                    <p><strong>POS</strong>{formatAmount(item.card_amount)}</p>
                  </div>

                  {item.status === "annulled" && item.annulment_reason && (
                    <p className="cash-history-reason"><strong>Motivo annullamento:</strong> {item.annulment_reason}</p>
                  )}

                  {item.status === "rejected" && item.can_restore && (
                    <div className="cash-history-restore">
                      <button
                        type="button"
                        className="cash-action-secondary"
                        disabled={restoreBusy}
                        onClick={(event) => {
                      const dialog = event.currentTarget
                        .closest("article")
                        .querySelector(".cash-history-restore-dialog");
                      if (dialog && !dialog.open) {
                        dialog.showModal();
                        dialog.querySelector("h3")?.focus();
                      }
                    }}
                      >
                        Ripristina chiusura
                      </button>
                    </div>
                  )}

                  {item.status === "approved" && item.can_annul === true && (
                    <div className="cash-history-actions">
                      {annulment.id !== item.id ||
                      annulment.contextKey !== key ? (
                        <button
                          type="button"
                          onClick={() => setAnnulment({
                            id: item.id,
                            contextKey: key,
                            reason: "",
                            busy: false,
                            error: "",
                          })}
                        >
                          Annulla chiusura
                        </button>
                      ) : (
                        <div className="cash-history-annul-form">
                          <p>
                            La chiusura sarà esclusa dalla contabilizzazione.

                          </p>
                          <label>
                            Motivo dell'annullamento
                            <textarea
                              value={annulment.reason}
                              maxLength={1000}
                              disabled={annulment.busy}
                              onChange={(event) => setAnnulment((previous) => ({
                                ...previous,
                                reason: event.target.value,
                              }))}
                            />
                          </label>
                          {annulment.error && (
                            <p role="alert">{annulment.error}</p>
                          )}
                          <button
                            type="button"
                            disabled={!annulment.reason.trim() || annulment.busy}
                            onClick={confirmAnnulment}
                          >
                            {showAnnulmentBusy
                              ? "Annullamento in corso..."
                              : "Conferma annullamento"}
                          </button>
                          <button
                            type="button"
                            disabled={annulment.busy}
                            onClick={() => setAnnulment({
                              id: null,
                              contextKey: null,
                              reason: "",
                              busy: false,
                              error: "",
                            })}
                          >
                            Indietro
                          </button>
                        </div>
                      )}
                    </div>
                  )}
                  {item.status === "rejected" && item.can_restore && (
                    <dialog
                      className="cash-review-month-dialog cash-history-restore-dialog"
                      aria-label="Ripristina chiusura"
                    >
                      <h3 tabIndex={-1}>Ripristina chiusura</h3>

                      <p>
                        La chiusura tornerà tra quelle da verificare.
                        Non sarà contabilizzata automaticamente.
                      </p>

                      <dl>
                        <dt>Data chiusura</dt>
                        <dd>{formatDate(item.date)}</dd>
                        <dt>Importo totale</dt>
                        <dd>{formatAmount(item.total_amount)}</dd>
                      </dl>

                      <div className="cash-history-dialog-actions">
                        <button
                          type="button"
                          onClick={(event) =>
                            event.currentTarget.closest("dialog").close()
                          }
                        >
                          Annulla
                        </button>

                        <button
                          type="button"
                          disabled={restoreBusy}
                          onClick={(event) => {
                            event.currentTarget.closest("dialog").close();
                            restoreClosure(item);
                          }}
                        >
                          Conferma ripristino
                        </button>
                      </div>
                    </dialog>
                  )}
                  </div>
                </article>
                );
              })}

              {pageCount > 1 && (
                <nav className="cash-history-pagination"
                     aria-label="Pagine storico chiusure">
                  <button type="button"
                    disabled={currentPage === 1 || restoreBusy || annulment.busy}
                    onClick={() => setPage(currentPage - 1)}>
                    Precedente
                  </button>
                  <span>Pagina {currentPage} di {pageCount}</span>
                  <button type="button"
                    disabled={currentPage === pageCount || restoreBusy || annulment.busy}
                    onClick={() => setPage(currentPage + 1)}>
                    Successiva
                  </button>
                </nav>
              )}
            </div>
          )}
        </div>
      </section>
    </main>
  );
}
