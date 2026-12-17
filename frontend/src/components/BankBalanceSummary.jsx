import {
  bankBalanceAnomalies,
  formatBankMoney,
} from "../bankImportReview.js";

export default function BankBalanceSummary({ draft }) {
  const check = draft.review_balance_check ?? {};
  const balances = draft.extraction_metadata?.balances ?? {};
  const anomalies = bankBalanceAnomalies(draft);

  const metrics = [
    ["Saldo iniziale", balances.opening],
    ["Saldo finale banca", balances.closing],
    ["Differenza", check.difference],
    ["Totale entrate", check.total_credits],
    ["Totale uscite", check.total_debits],
    ["Movimenti", check.active_rows],
  ];

  const checks = [
    ["Saldo complessivo", check.status],
    ["Totali entrate e uscite", check.totals_status],
    ["Saldi progressivi", check.running_balance_status],
  ];

  const labels = {
    ok: "Corretto",
    mismatch: "Anomalia",
    not_available: "Non verificabile",
  };

  return (
    <section className="bank-balance-summary">
      <h3>Riepilogo quadratura</h3>

      <div className="bank-balance-grid">
        {metrics.map(([label, value]) => (
          <div className="bank-balance-metric" key={label}>
            <span>{label}</span>
            <strong>{label === "Movimenti" ? (value ?? "—") : formatBankMoney(value)}</strong>
          </div>
        ))}
      </div>

      <div className="bank-balance-checks">
        {checks.map(([label, status]) => (
          <div className="bank-balance-check" key={label}>
            <span>{label}</span>
            <strong data-status={status ?? "not_available"}>
              {labels[status] ?? "Non verificabile"}
            </strong>
          </div>
        ))}
      </div>

      {check.requires_ocr ? (
        <p role="alert" className="bank-review-warning">
          Il documento richiede una lettura OCR prima
          di poter essere confermato.
        </p>
      ) : !check.calculation_complete ? (
        <p role="alert" className="bank-review-warning">
          Completa i movimenti per aggiornare la quadratura.
        </p>
      ) : anomalies.length > 0 ? (
        <p role="alert" className="bank-review-warning">
          Sono presenti anomalie di quadratura.
          Correggi i movimenti oppure autorizza
          esplicitamente le differenze con una motivazione.
        </p>
      ) : checks.every(([, status]) => status === "ok") ? (
        <p className="bank-review-success">
          Tutti i controlli di quadratura sono corretti.
        </p>
      ) : (
        <p className="bank-review-warning">
          Alcuni controlli non sono verificabili.
          Controlla manualmente il documento originale.
        </p>
      )}

      {check.running_balance_structure_changed && (
        <p className="bank-review-warning">
          Le modifiche alla struttura dei movimenti
          impediscono la verifica dei saldi progressivi.
        </p>
      )}
    </section>
  );
}
