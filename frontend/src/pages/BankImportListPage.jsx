import { useDelayedLoading } from "../components/useDelayedLoading";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useTenantApi } from "../ApiContext";
import { createBankImportApi } from "../bankImportApi.js";

const PAGE_SIZE = 25;

const STATUS_LABELS = {
  pending: "Da verificare",
  confirmed: "Confermato",
  discarded: "Scartato",
  failed: "Non elaborato",
};

export default function BankImportListPage() {
  const tenantApi = useTenantApi();
  const api = useMemo(
    () => createBankImportApi(tenantApi.fetch),
    [tenantApi]
  );

  const [status, setStatus] = useState("pending");
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState(null);

  const requestKey = `${status}:${offset}:${revision}`;

  useEffect(() => {
    let active = true;

    api.list({ status, offset, limit: PAGE_SIZE })
      .then(data => {
        if (active) {
          setResult({ key: requestKey, data, error: "" });
        }
      })
      .catch(error => {
        if (active) {
          setResult({
            key: requestKey,
            data: null,
            error: error.message,
          });
        }
      });

    return () => {
      active = false;
    };
  }, [api, status, offset, requestKey]);

  const current = result?.key === requestKey ? result : null;
  const items = current?.data?.items ?? [];
  const showListLoading = useDelayedLoading(
    !current, api, requestKey
  );

  return (
    <main className="main bank-review-page">
      <Link to="/upload">← Torna ai caricamenti</Link>

      <section className="bank-review-heading">
        <h2>Estratti conto bancari</h2>
        <p>Consulta e riprendi le revisioni dei documenti.</p>
      </section>

      <section className="bank-movements">
        <div className="bank-movement-filters">
          {[
            ["pending", "Da verificare"],
            ["confirmed", "Confermati"],
            ["discarded", "Scartati"],
            ["all", "Tutti"],
          ].map(([value, label]) => (
            <button
              key={value}
              type="button"
              className={status === value ? "active" : ""}
              aria-pressed={status === value}
              onClick={() => {
                setStatus(value);
                setOffset(0);
              }}
            >
              {label}
            </button>
          ))}
        </div>

        {showListLoading && (
          <p role="status">Caricamento documenti...</p>
        )}

        {current?.error && (
          <div role="alert" className="bank-review-warning">
            <p>{current.error}</p>
            <button
              type="button"
              onClick={() => setRevision(value => value + 1)}
            >
              Riprova
            </button>
          </div>
        )}

        {current?.data && (
          <>
            <div className="bank-draft-list">
              {items.map(item => (
                <article className="bank-draft-item" key={item.id}>
                  <div>
                    <strong>{item.original_filename}</strong>
                    <p>Mese: {item.month}</p>
                    <span data-status={item.status}>
                      {STATUS_LABELS[item.status] ?? item.status}
                    </span>
                  </div>

                  <Link to={`/bank-imports/review/${item.id}`}>
                    {item.status === "pending"
                      ? "Apri revisione"
                      : "Visualizza documento"}
                  </Link>
                </article>
              ))}

              {!items.length && (
                <p>Nessun documento presente in questa pagina.</p>
              )}
            </div>

            <div className="bank-movement-pagination">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(value =>
                  Math.max(0, value - PAGE_SIZE)
                )}
              >
                Precedente
              </button>

              <span>Pagina {offset / PAGE_SIZE + 1}</span>

              <button
                type="button"
                disabled={!current.data.has_more}
                onClick={() => setOffset(value => value + PAGE_SIZE)}
              >
                Successiva
              </button>
            </div>
          </>
        )}
      </section>
    </main>
  );
}
