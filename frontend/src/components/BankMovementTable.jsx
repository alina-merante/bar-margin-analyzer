import MovementTypeSelect from "./MovementTypeSelect.jsx";
import { useState } from "react";
import { numberToWords } from "../numberWords.js";
import {
  bankReviewCounts,
  bankRowNeedsReview,
  bankRowNeedsSign,
  bankRowIsDuplicate,
  filterBankRows,
  paginateBankRows,
  formatBankMoney,
} from "../bankImportReview.js";

export default function BankMovementTable({
  draft,
  canEdit = false,
  canReview = false,
  busy = false,
  forcedRowIds = [],
  onForceChange,
  onEdit,
  onSignChange,
  onDelete,
  onAdd,
}) {
  const [filter, setFilter] = useState(
    draft.status === "pending" && bankReviewCounts(draft).review > 0
      ? "review"
      : "all"
  );
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);

  const counts = bankReviewCounts({
    ...draft,
    rows: filterBankRows(draft, "all", search),
  });
  const totalMovements = bankReviewCounts(draft).all;
  const filtered = filterBankRows(draft, filter, search);
  const pagination = paginateBankRows(filtered, page, 25);
  const editable = canEdit && draft.status === "pending";

  const filters = [
    ["all", "Tutti"],
    ["review", "Da correggere"],
    ["duplicates", "Duplicati"],
  ];

  function formatDate(value) {
    return value ? value.split("-").reverse().join("/") : "Non indicata";
  }

  return (
    <section className="bank-movements">
      <div className="bank-section-heading">
        <h3>Movimenti bancari</h3>
        <span>{totalMovements === 1 ? "Un movimento" : `${numberToWords(totalMovements)} movimenti`}</span>
      </div>

      <div className="bank-movement-filters">
        {filters.map(([value, label]) => (
          <button
            key={value}
            type="button"
            className={filter === value ? "active" : ""}
            aria-pressed={filter === value}
            onClick={() => {
              setFilter(value);
              setPage(1);
            }}
          >
            {label} ({counts[value]})
          </button>
        ))}
      </div>

      <div className="bank-movement-toolbar">
        <input
          type="search"
          aria-label="Cerca movimento bancario"
          placeholder="Cerca movimento..."
          value={search}
          onChange={event => {
            setSearch(event.target.value);
            setPage(1);
          }}
        />

        {editable && (
          <button type="button" disabled={busy} onClick={onAdd}>
            + Aggiungi movimento
          </button>
        )}
      </div>

      <div className={`bank-movement-table${editable ? "" : " read-only"}`}>
        <div className="bank-movement-header" aria-hidden="true">
          <span>Data contabile</span>
          <span>Descrizione</span>
          <span>Importo</span>
          <span>Stato</span>
          {editable && <span>Azioni</span>}
        </div>

        {pagination.rows.map(row => {
          const duplicate = bankRowIsDuplicate(row, draft);
          const needsReview = bankRowNeedsReview(row, draft);
          const forced = forcedRowIds.includes(row.id);

          return (
            <article className="bank-movement-item" data-review={needsReview || duplicate ? "needed" : undefined} key={row.id}>
              <div className="bank-movement-date">
                <span>{formatDate(row.booking_date)}</span>
                {row.value_date && (
                  <small>Valuta: {formatDate(row.value_date)}</small>
                )}
              </div>

              <div className="bank-movement-description">
                {row.description || "Descrizione mancante"}
              </div>

              <strong
                className="bank-movement-amount"
                data-tone={
                  needsReview || row.amount == null ? "neutral" :
                  Number(row.amount) > 0 ? "credit" :
                  Number(row.amount) < 0 ? "debit" : "neutral"
                }
              >
                {formatBankMoney(row.amount)}
              </strong>

              <div className="bank-movement-status">
                {bankRowNeedsSign(row) && editable && row.amount != null ? (
                  <MovementTypeSelect
                    label={`Tipo movimento ${row.position}`}
                    disabled={busy}
                    onChange={type => onSignChange(row, type)}
                  />
                ) : needsReview && (
                  <span data-status="warning">Da correggere</span>
                )}
                {duplicate && (
                  <span data-status="warning">Possibile duplicato</span>
                )}
                {!needsReview && !duplicate && (
                  <span data-status="ok">
                    {(row.flags ?? []).some(flag => flag.resolved)
                      ? "Verificato"
                      : "Regolare"}
                  </span>
                )}
              </div>

              {editable && (
                <div className="bank-movement-actions">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onEdit(row)}
                      className="invoice-icon-btn correct"
                      aria-label="Modifica movimento"
                      title="Modifica movimento"
                    >
                      ✏️
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onDelete(row)}
                      className="invoice-icon-btn delete"
                      aria-label="Elimina movimento"
                      title="Elimina movimento"
                    >
                      🗑️
                    </button>
                </div>
              )}

              {needsReview && !bankRowNeedsSign(row) && (
                <div className="bank-movement-problem">
                  {(row.flags ?? [])
                    .filter(flag => !flag.resolved)
                    .map((flag, index) => (
                      <span key={index}>
                        {flag.message || flag.code}
                      </span>
                    ))}
                </div>
              )}

              {duplicate && draft.status === "pending" && (
                <div className="bank-duplicate-choice">
                  <p>
                    Occorrenze già registrate:{" "}
                    {Number(draft.duplicate_candidates[row.id]) === 1
                      ? "una"
                      : numberToWords(Number(draft.duplicate_candidates[row.id]))}.
                    Il sistema escluderà le occorrenze già presenti.
                  </p>

                  {canReview && (
                    <label>
                      <input
                        type="checkbox"
                        checked={forced}
                        disabled={busy}
                        onChange={event =>
                          onForceChange(row.id, event.target.checked)
                        }
                      />
                      Importa comunque come movimento distinto
                    </label>
                  )}
                </div>
              )}
            </article>
          );
        })}

        {pagination.rows.length === 0 && (
          <p>Nessun movimento corrispondente ai filtri.</p>
        )}
      </div>

      <div className="bank-movement-pagination">
        <span>
          {numberToWords(pagination.totalRows)} {pagination.totalRows === 1 ? "risultato" : "risultati"} su {numberToWords(totalMovements)}
        </span>

        {pagination.totalPages > 1 && <div>
          <button
            type="button"
            disabled={pagination.page <= 1}
            onClick={() => setPage(pagination.page - 1)}
          >
            Precedente
          </button>

          <span>
            {pagination.page} / {pagination.totalPages}
          </span>

          <button
            type="button"
            disabled={pagination.page >= pagination.totalPages}
            onClick={() => setPage(pagination.page + 1)}
          >
            Successiva
          </button>
        </div>}
      </div>
    </section>
  );
}
