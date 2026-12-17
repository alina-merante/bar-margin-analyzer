import { useDelayedLoading } from "./useDelayedLoading";
import { useState } from "react";

export default function BankMovementEditor({
  row = null,
  busy = false,
  onSave,
  onCancel,
}) {
  const [form, setForm] = useState({
    booking_date: row?.booking_date ?? "",
    value_date: row?.value_date ?? "",
    description: row?.description ?? "",
    amount: row?.amount ?? "",
  });

  const [error, setError] = useState("");
  const showSaving = useDelayedLoading(busy);

  function change(field, value) {
    setForm(previous => ({ ...previous, [field]: value }));
    setError("");
  }

  async function submit(event) {
    event.preventDefault();

    const amount = form.amount.trim().replace(",", ".");
    const description = form.description.trim();

    if (!form.booking_date || !description || !amount) {
      setError("Completa tutti i campi obbligatori.");
      return;
    }

    if (
      !/^-?\d+(\.\d{1,2})?$/.test(amount) ||
      !Number.isFinite(Number(amount)) ||
      Math.abs(Number(amount)) >= 10000000000
    ) {
      setError("Inserisci un importo valido con massimo due decimali.");
      return;
    }

    try {
      await onSave({
        booking_date: form.booking_date,
        value_date: form.value_date || null,
        description,
        amount,
      });
    } catch (err) {
      setError(err.message || "Salvataggio non riuscito.");
    }
  }

  return (
    <section className="bank-movement-editor">
      <h3>
        {row ? "Modifica movimento" : "Aggiungi movimento"}
      </h3>

      <form onSubmit={submit}>
        <fieldset disabled={busy}>
          <div className="bank-editor-grid">
            <label>
              Data contabile *
              <input
                type="date"
                required
                min="1990-01-01"
                max="2100-12-31"
                value={form.booking_date}
                onChange={event =>
                  change("booking_date", event.target.value)
                }
              />
            </label>

            <label>
              Data valuta
              <input
                type="date"
                min="1990-01-01"
                max="2100-12-31"
                value={form.value_date}
                onChange={event =>
                  change("value_date", event.target.value)
                }
              />
            </label>

            <label className="bank-editor-description">
              Descrizione *
              <textarea
                required
                maxLength={4000}
                rows={3}
                value={form.description}
                onChange={event =>
                  change("description", event.target.value)
                }
              />
            </label>

            <label>
              Importo (€) *
              <input
                type="text"
                inputMode="decimal"
                required
                value={form.amount}
                onChange={event =>
                  change("amount", event.target.value)
                }
              />
              <small>
                Positivo per entrate, negativo per uscite.
              </small>
            </label>
          </div>

          {error && <p role="alert">{error}</p>}

          <div className="bank-editor-actions">
            <button type="button" onClick={onCancel}>
              Annulla
            </button>
            <button type="submit">
              {showSaving ? "Salvataggio..." : "Salva movimento"}
            </button>
          </div>
        </fieldset>
      </form>
    </section>
  );
}
