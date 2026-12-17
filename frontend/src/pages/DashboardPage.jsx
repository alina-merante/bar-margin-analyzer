import { useDelayedLoading } from "../components/useDelayedLoading";
import { Link } from "react-router-dom";
import { useMemo } from "react";
import {
  formatCivilDateDMY,
  formatDayAgeLabel,
  getCivilDateAgeInDays,
  getInvoiceRemainingAmount,
  getReminderToneForAge,
  getTimestampAgeInLocalDays,
  isInvoiceInDueMonth,
  isInvoiceOverdue,
  isInvoiceUnpaid,
  isInvoiceUrgent,
  isCurrentCalendarMonth,
} from "../invoiceDateStatus";

function formatEuro(value) {
  return new Intl.NumberFormat("it-IT", {
    style: "currency",
    currency: "EUR",
    useGrouping: "always",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number(value) || 0);
}

function formatMonthLabel(month) {
  if (!month) return "-";
  const [year, monthNum] = month.split("-").map(Number);
  return new Intl.DateTimeFormat("it-IT", {
    month: "long",
    year: "numeric",
  }).format(new Date(year, monthNum - 1, 1));
}

function formatMonthShort(month) {
  if (!month) return "-";
  const [year, monthNum] = month.split("-").map(Number);
  return new Intl.DateTimeFormat("it-IT", {
    month: "short",
  }).format(new Date(year, monthNum - 1, 1));
}

function getReminderAge(value, isCivilDate) {
  return isCivilDate
    ? getCivilDateAgeInDays(value)
    : getTimestampAgeInLocalDays(value);
}

function daysAgoLabel(value, isCivilDate = false) {
  return formatDayAgeLabel(getReminderAge(value, isCivilDate));
}

function getReminderTone(value, fallbackTone = "danger", isCivilDate = false) {
  return getReminderToneForAge(getReminderAge(value, isCivilDate), fallbackTone);
}



function ReminderIcon({ name }) {
  const paths = {
    cash: <><rect x="3" y="7" width="18" height="14" rx="2"/><path d="M6 7V3h12v4M7 12h10M7 17h2m3 0h2m3 0h1"/></>,
    bank: <><path d="M3 9l9-6 9 6H3Zm0 12h18M6 10v8m6-8v8m6-8v8"/></>,
    invoice: <><path d="M6 3h12v18l-3-2-3 2-3-2-3 2V3Z"/><path d="M9 8h6m-6 4h6m-6 4h4"/></>,
    clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
    sun: <><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2"/></>,
  };

  return (
    <svg width="22" height="22" viewBox="0 0 24 24"
      fill="none" stroke="currentColor" strokeWidth="1.7"
      strokeLinecap="round" strokeLinejoin="round"
      aria-hidden="true">
      {paths[name]}
    </svg>
  );
}

function CategoryExpensesChart({ items }) {
  const colors = [
    "#c8813a", "#39785b", "#92704e",
    "#547c96", "#b65b50", "#8b729c",
    "#b5a052", "#766c62"
  ];

  const rows = items
    .map(item => ({
      category: item.category || "Altro",
      amount: Number(item.total_amount ?? item.expenses ?? 0)
    }))
    .filter(item => Number.isFinite(item.amount) && item.amount !== 0)
    .sort((a, b) => b.amount - a.amount);

  const total = rows.reduce((sum, item) => sum + item.amount, 0);
  const canDraw = total > 0 && rows.every(item => item.amount > 0);
  const segments = rows.map((item, index) => {
    const start = canDraw
      ? rows.slice(0, index).reduce(
          (sum, row) => sum + row.amount / total * 100,
          0
        )
      : 0;

    const percent = canDraw ? item.amount / total * 100 : 0;

    return {
      ...item, percent, start,
      color: colors[index % colors.length]
    };
  });

  const gradient = segments.map(item =>
    `${item.color} ${item.start}% ${item.start + item.percent}%`
  ).join(", ");

  return (
    <article className="card dashboard-category-card">
      <div className="card-title">Costi per categoria</div>

      {!rows.length ? (
        <p className="category-empty">
          Nessun costo contabilizzato nel mese selezionato.
        </p>
      ) : (
        <div className="category-chart-layout">
          {canDraw && (
            <div className="category-donut"
              style={{ background: `conic-gradient(${gradient})` }}
              aria-hidden="true">
              <div className="category-donut-center">
                <span>Totale</span>
                <strong>{formatEuro(total)}</strong>
              </div>
            </div>
          )}

          <ul className="category-chart-legend">
            {segments.map((item, index) => (
              <li key={`${item.category}-${index}`}>
                <span className="category-color"
                  style={{ background: item.color }} />
                <span className="category-name">{item.category}</span>
                <span className="category-amount">
                  <strong>{formatEuro(item.amount)}</strong>
                  {canDraw && <small>{item.percent.toFixed(1).replace(".", ",")}%</small>}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </article>
  );
}

export default function DashboardPage({
  month,
  loading,
  error,
  onExportPdf,
  pnl = { revenue: 0, expenses: 0, profit: 0 },
  trend = [],
  topProductsList = [],
  expensesByCategory = [],
  pendingInvoices = [],
  pendingInvoicesAmount = 0,
  previousOverdueInvoices = [],
  previousOverdueInvoicesAmount = 0,
  invoices = [],
  latestPosUploadDate = null,
  latestPosUploadDateIsCivil = false,
  latestBankTransactionDate = null,
}) {
  const monthLabel = formatMonthLabel(month);
  const hasPreviousOverdueInvoices = previousOverdueInvoices.length > 0;
  const today = new Date();

  const currentMonthInvoices = useMemo(() => {
    return invoices.filter((invoice) => isInvoiceInDueMonth(invoice, month));
  }, [invoices, month]);

  const paidInvoices = currentMonthInvoices.filter((invoice) => invoice.status === "paid");
  const allOverdueInvoices = invoices.filter(
    (invoice) => isInvoiceOverdue(invoice, today) && isInvoiceUnpaid(invoice)
  );
  const dueInvoices = currentMonthInvoices.filter(isInvoiceUnpaid);
  const overdueInvoices = dueInvoices.filter((invoice) => isInvoiceOverdue(invoice, today));
  const dueSoonInvoices = invoices
    .filter((invoice) => isInvoiceUrgent(invoice, today))
    .sort((a, b) => String(a.due_date).localeCompare(String(b.due_date)));
  const overdueInvoicesAmount = allOverdueInvoices.reduce(
    (sum, invoice) => sum + getInvoiceRemainingAmount(invoice),
    0
  );

  const criticalInvoices = [...dueInvoices].sort((a, b) =>
    String(a.due_date).localeCompare(String(b.due_date))
  );
  const showTodayReminders = isCurrentCalendarMonth(month, today);

  const marginPercent =
    Number(pnl.revenue) > 0
      ? Math.max(0, (Number(pnl.profit) / Number(pnl.revenue)) * 100)
      : 0;

  const hasTrendData = trend.some(
    item => (Number(item.revenue) || 0) !== 0 ||
            (Number(item.expenses) || 0) !== 0
  );

  const trendMax = Math.max(
    ...trend.flatMap((item) => [
      Number(item.revenue) || 0,
      Number(item.expenses) || 0,
    ]),
    1
  );

  const maxProductQty = Math.max(
    ...topProductsList.map((p) => Number(p.quantity) || 0),
    1
  );

  const todayLabel = `${new Intl.DateTimeFormat("it-IT", {
    weekday: "long",
  }).format(today)} ${formatCivilDateDMY(today)}`;

  const firstDueInvoice = dueSoonInvoices[0];

  const reminders = [
    {
      icon: "cash",
      badge: daysAgoLabel(latestPosUploadDate, latestPosUploadDateIsCivil),
      title: "Cassa",
      text: latestPosUploadDate
        ? `Ultima chiusura cassa del ${formatCivilDateDMY(latestPosUploadDate)}`
        : "Chiusura cassa non ancora caricata",
      action: latestPosUploadDate ? "Aggiorna" : "Carica ora",
      to: "/upload",
      tone: getReminderTone(latestPosUploadDate, "danger", latestPosUploadDateIsCivil),
    },
    {
      icon: "bank",
      badge: daysAgoLabel(latestBankTransactionDate, true),
      title: "Movimenti bancari",
      text: latestBankTransactionDate
        ? `Ultimo movimento registrato il ${formatCivilDateDMY(latestBankTransactionDate)}`
        : "Nessun movimento bancario registrato",
      action: latestBankTransactionDate ? "Aggiorna" : "Carica ora",
      to: "/upload",
      tone: getReminderTone(latestBankTransactionDate, "warning", true),
    },
    {
  icon: "invoice",
  badge: allOverdueInvoices.length ? "SCADUTA" : "OK",
  title: "Fatture scadute",
  text: allOverdueInvoices.length
    ? `${allOverdueInvoices.length} ${
        allOverdueInvoices.length === 1
          ? "fattura scaduta"
          : "fatture scadute"
      } · totale ${formatEuro(overdueInvoicesAmount)}`
    : "Nessuna fattura scaduta.",
  action: allOverdueInvoices.length ? "Paga ora" : "Vedi dettagli",
  to: "/invoices",
  tone: allOverdueInvoices.length ? "danger" : "neutral",
},
    {
      icon: "clock",
      badge: firstDueInvoice ? "TRA POCO" : "OK",
      title: firstDueInvoice?.supplier || "Prossime scadenze",
      text: firstDueInvoice
        ? `${formatEuro(getInvoiceRemainingAmount(firstDueInvoice))} · scade il ${formatCivilDateDMY(
            firstDueInvoice.due_date
          )}`
        : "Nessuna fattura in scadenza nei prossimi 5 giorni.",
      action: "Vedi dettagli",
      to: "/invoices",
      tone: firstDueInvoice ? "warning" : "neutral",
    },
  ];

  const showDashboardLoading = useDelayedLoading(loading);

  if (loading) {
    return (
      <main className="main">
        {showDashboardLoading && (
          <div className="card" role="status">
            <div className="card-title">Caricamento dashboard</div>
            <div className="card-sub">Sto recuperando i dati del mese selezionato.</div>
          </div>
        )}
      </main>
    );
  }

  if (error) {
    return (
      <main className="main">
        <div className="card">
          <div className="card-title">Errore caricamento</div>
          <div className="card-sub">{error}</div>
        </div>
      </main>
    );
  }

  return (
    <main className="main dashboard-page">
      <div className="dashboard-header">
        <div>
          <h1 className="dashboard-title">Panoramica attività</h1>
          <p className="dashboard-subtitle">
            Panoramica {monthLabel}
          </p>
        </div>

        <div className="dashboard-actions">
          <button
            type="button"
            className="dashboard-export-btn"
            onClick={onExportPdf}
            disabled={!onExportPdf}
          >
            📄 Esporta PDF
          </button>

          <Link to="/upload" className="dashboard-upload-btn">
            ⬆️ Carica documento
          </Link>
        </div>
      </div>

      {hasPreviousOverdueInvoices ? (
  <div className="previous-overdue-alert">
    <div className="previous-overdue-icon" aria-hidden="true">
          <svg width="22" height="22" viewBox="0 0 24 24"
               style={{ display: "block" }}>
            <path d="M12 2 L23 21 H1 Z"
                  fill="#F5B800" stroke="#D99A00"
                  strokeLinejoin="round"/>
            <path d="M12 8 V14" stroke="#513500"
                  strokeWidth="2" strokeLinecap="round"/>
            <circle cx="12" cy="17.5" r="1" fill="#513500"/>
          </svg>
        </div>

    <div>
      <strong>
        Hai {previousOverdueInvoices.length} {previousOverdueInvoices.length === 1 ? "fattura arretrata" : "fatture arretrate"} da pagare.
      </strong>
      <p>
        Totale arretrato: {formatEuro(previousOverdueInvoicesAmount)}. Sono incluse
        le fatture scadute dello stesso anno, nei mesi precedenti al mese selezionato.
      </p>
    </div>

    <Link to="/invoices?tab=year-overdue" className="previous-overdue-link">
  Vai alle fatture →
</Link>
  </div>
) : null}

      <section className="dashboard-kpi-grid">
        <article className="dashboard-kpi-card dark">
          <div className="kpi-label">Margine netto</div>
          <div className="kpi-value">{formatEuro(pnl.profit)}</div>

          <div className="margin-meter">
            <div className="margin-bar-wrap">
              <div
                className="margin-bar-fill"
                style={{ width: `${Math.min(100, Math.max(8, marginPercent))}%` }}
              />
            </div>

            <div className="margin-labels">
              <span>0%</span>
              <span className="margin-highlight">{marginPercent.toFixed(0)}%</span>
              <span>100%</span>
            </div>
          </div>
        </article>

        <article className="dashboard-kpi-card">
          <div className="kpi-label">Ricavi totali</div>
          <div className="kpi-value">{formatEuro(pnl.revenue)}</div>
          <span className="kpi-pill green">Ricavi registrati</span>
        </article>

        <article className="dashboard-kpi-card">
          <div className="kpi-label">Costi totali</div>
          <div className="kpi-value">{formatEuro(pnl.expenses)}</div>
          <span className="kpi-pill red">Spese registrate</span>
        </article>

        <article className="dashboard-kpi-card">
          <div className="kpi-label">Da pagare</div>
          <div className="kpi-value">{formatEuro(pendingInvoicesAmount)}</div>
          <span className="kpi-pill yellow">{pendingInvoices.length} in sospeso</span>
        </article>
      </section>

      <section className="dashboard-content-grid">
        <div className="dashboard-left-column">
        <article className="card dashboard-chart-card">
          <div className="card-title">Ricavi vs Costi</div>
          <div className="card-sub">Ultimi 6 mesi</div>

          {hasTrendData ? (
          <>
          <div className="chart-bars dashboard-chart-bars">
            {trend.map((item) => {
              const revenue = Number(item.revenue) || 0;
              const expenses = Number(item.expenses) || 0;
              const active = item.month === month;

              return (
                <div
                  className="bar-group"
                  key={item.month}
                  title={`${item.month}: ricavi ${formatEuro(revenue)} · costi ${formatEuro(expenses)}`}
                  aria-label={`${item.month}: ricavi ${formatEuro(revenue)}, costi ${formatEuro(expenses)}`}
                >
                  <div className="bar-pair">
                    <div
                      className={`bar ricavi ${active && revenue > 0 ? "active-bar" : ""} ${
    revenue === 0 ? "zero-bar" : ""
  }`}
  style={{
    height: `${(revenue / trendMax) * 100}%`,
  }}
       />
                    <div
                      className={`bar costi ${active && expenses > 0 ? "active-cost-bar" : ""} ${
    expenses === 0 ? "zero-bar" : ""
  }`}
  style={{
    height: `${(expenses / trendMax) * 100}%`,
  }}                    />
                  </div>

                  <div className={`bar-month ${active ? "active-month" : ""}`}>
                    {formatMonthShort(item.month)}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="chart-legend">
            <div className="legend-item">
              <span className="legend-dot legend-ricavi" /> Ricavi
            </div>
            <div className="legend-item">
              <span className="legend-dot legend-costi" /> Costi
            </div>
          </div>
          </>
          ) : (
            <p className="small-muted">
              Nessun ricavo o costo registrato negli ultimi 6 mesi.
            </p>
          )}
        </article>


        <CategoryExpensesChart
          items={expensesByCategory}
        />
        </div>

        <div className="dashboard-right-column">
          <article className="card">
            <div className="card-title">Prodotti top</div>
            <div className="card-sub">Per quantità venduta · {monthLabel}</div>

            <div className="product-list">
              {topProductsList.slice(0, 3).map((product, index) => {
                const qty = Number(product.quantity) || 0;
                const width = (qty / maxProductQty) * 100;

                return (
                  <div className="product-item" key={product.product || index}>
                    <div className="product-rank">{index + 1}</div>

                    <div className="product-info">
                      <div className="product-name">
                        {product.product}
                      </div>

                      <div className="product-bar-wrap">
                        <div
                          className="product-bar-fill"
                          style={{ width: `${Math.max(12, width)}%` }}
                        />
                      </div>
                    </div>

                    <div className="product-stat">
                      <div className="product-qty">{qty.toFixed(0)}</div>
                      <div className="product-rev">{formatEuro(product.revenue)}</div>
                    </div>
                  </div>
                );
              })}

              {!topProductsList.length ? (
                <p className="small-muted">Nessun prodotto disponibile.</p>
              ) : null}
            </div>
          </article>

          <article className="card dashboard-invoices-card">
            <div className="invoice-card-head">
              <div>
                <div className="card-title">Fatture</div>
              </div>

              <Link to="/invoices" className="see-all-btn">
                Vedi tutte →
              </Link>
            </div>

            <div className="invoice-mini-stats">
              <div className="invoice-mini-stat paid">
                <strong>{paidInvoices.length}</strong>
                <span>Pagate</span>
              </div>

              <div className="invoice-mini-stat due">
                <strong>{dueInvoices.length}</strong>
                <span>Da pagare</span>
              </div>

              <div className="invoice-mini-stat overdue">
                <strong>{overdueInvoices.length}</strong>
                <span>Di cui scadute</span>
              </div>
            </div>

            <div
              className={`invoice-critical-list${criticalInvoices.length ? "" : " is-empty"}`}
              tabIndex={criticalInvoices.length > 0 ? 0 : undefined}
              role="region"
              aria-label="Elenco fatture da pagare"
            >
              {criticalInvoices.length ? (
                criticalInvoices.map((invoice) => {
                  const overdue = isInvoiceOverdue(invoice, today);
                  const urgent = !overdue && isInvoiceUrgent(invoice, today);

                  return (
                    <div
                      key={invoice.id}
                      className={`invoice-critical-item ${
                        overdue ? "overdue" : `due${urgent ? " urgent" : " future"}`
                      }`}
                    >
                      <div className="invoice-critical-icon">
                        {overdue ? "⚠️" : urgent ? "⏰" : "🧾"}
                      </div>

                      <div className="invoice-critical-info">
                        <strong>{invoice.supplier || "Fornitore"}</strong>
                        <span>
                          {overdue
                            ? "Scaduta il"
                            : urgent
                              ? "in scadenza il"
                              : "da pagare entro il"}{" "}
                          {formatCivilDateDMY(invoice.due_date)}
                        </span>
                      </div>

                      <div className="invoice-critical-amount">
                        {formatEuro(getInvoiceRemainingAmount(invoice))}
                      </div>
                    </div>
                  );
                })
              ) : (
                <p className="small-muted">Nessuna fattura da pagare nel mese selezionato.</p>
              )}
            </div>
          </article>
        </div>
      </section>

      {showTodayReminders ? (
      <section className="daily-reminder-card">
        <div className="daily-reminder-head">
          <div className="daily-reminder-icon"><ReminderIcon name="sun" /></div>

          <div>
            <h2>Promemoria di oggi — {todayLabel}</h2>
            <p>Controlla questi punti prima di iniziare la giornata</p>
          </div>
        </div>

        <div className="daily-reminder-scroll">
          {reminders.map((item) => (
            <Link
              to={item.to}
              className={`daily-reminder-item ${item.tone}`}
              key={item.title}
            >
              <div className="daily-reminder-top">
                <span className="daily-reminder-big-icon"><ReminderIcon name={item.icon} /></span>
                <span className="daily-reminder-badge">{item.badge}</span>
              </div>

              <strong>{item.title}</strong>
              <p>{item.text}</p>

              <span className="daily-reminder-action">{item.action} →</span>
            </Link>
          ))}
        </div>
      </section>
      ) : null}
    </main>
  );
}