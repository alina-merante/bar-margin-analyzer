import { useEffect, useRef, useState } from "react";
import { NavLink } from "react-router-dom";


function SidebarIcon({ name }) {
  const icons = {
    coffee: <><path d="M3 8h14v5a6 6 0 0 1-6 6H9a6 6 0 0 1-6-6z"/><path d="M17 9h2a3 3 0 0 1 0 6h-2M3 22h18M7 2v3M12 2v3"/></>,
    dashboard: <><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></>,
    invoice: <><path d="M5 3l3 2 4-2 4 2 3-2v18l-3-2-4 2-4-2-3 2zM9 9h6M9 13h6"/></>,
    upload: <><path d="M12 16V3M7 8l5-5 5 5M3 16v4a1 1 0 0 0 1 1h16a1 1 0 0 0 1-1v-4"/></>,
    review: <><rect x="5" y="5" width="14" height="16" rx="2"/><rect x="9" y="2" width="6" height="5" rx="1"/><path d="m9 14 2 2 4-4"/></>,
    history: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
    logout: <><path d="M10 3H5v18h5M9 12h12m-5-5 5 5-5 5"/></>,
    menu: <><path d="M4 6h16M4 12h16M4 18h16"/></>,
    close: <><path d="m6 6 12 12M18 6 6 18"/></>,
    left: <><path d="m15 6-6 6 6 6"/></>,
    right: <><path d="m9 6 6 6-6 6"/></>,
  };

  return (
    <svg
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {icons[name]}
    </svg>
  );
}

const MONTHS = [
  "Gennaio",
  "Febbraio",
  "Marzo",
  "Aprile",
  "Maggio",
  "Giugno",
  "Luglio",
  "Agosto",
  "Settembre",
  "Ottobre",
  "Novembre",
  "Dicembre",
];

function formatMonthLabel(month) {
  if (!month) return "-";

  const [year, monthNum] = month.split("-").map(Number);

  return new Intl.DateTimeFormat("it-IT", {
    month: "long",
    year: "numeric",
  }).format(new Date(year, monthNum - 1, 1));
}

function shiftMonth(month, delta) {
  const [year, monthNum] = month.split("-").map(Number);
  const date = new Date(year, monthNum - 1 + delta, 1);

  const nextMonth = String(date.getMonth() + 1).padStart(2, "0");

  return `${date.getFullYear()}-${nextMonth}`;
}

export default function Sidebar({ user, month, setMonth, pendingInvoices = 0, bars, activeBar, onSelectBar, onLogout, canViewDashboard = false, canViewInvoices = false, canAccessUpload = false, canViewCashClosures = false, cashClosureNavigationEnabled = false }) {
  const [monthPickerOpen, setMonthPickerOpen] = useState(false);
  const [yearPickerOpen, setYearPickerOpen] = useState(false);
  const yearListRef = useRef(null);
  const yearButtonRef = useRef(null);

  useEffect(() => {
    if (!yearPickerOpen) return;

    const list = yearListRef.current;
    const selected = list?.querySelector('[aria-pressed="true"]');

    if (list && selected) {
      list.scrollTop = Math.max(0, selected.offsetTop - 80);
      selected.focus({ preventScroll: true });
    }
  }, [yearPickerOpen]);

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [barPickerOpen, setBarPickerOpen] = useState(false);
  const barPickerRef = useRef(null);
  const barButtonRef = useRef(null);
  const monthPickerRef = useRef(null);
  const monthButtonRef = useRef(null);
  const mobileMenuButtonRef = useRef(null);

  useEffect(() => {
    function closeOutside(event) {
      if (!monthPickerRef.current?.contains(event.target)) {
        setMonthPickerOpen(false);
        setYearPickerOpen(false);
      }
    }

    function closeOnEscape(event) {
      if (event.key !== "Escape") return;

      if (monthPickerOpen) {
        setMonthPickerOpen(false);
        setYearPickerOpen(false);
        monthButtonRef.current?.focus();
      } else if (mobileMenuOpen && !barPickerOpen) {
        setMobileMenuOpen(false);
        mobileMenuButtonRef.current?.focus();
      }
    }

    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("keydown", closeOnEscape);

    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [monthPickerOpen, mobileMenuOpen, barPickerOpen]);

  useEffect(() => {
    if (!barPickerOpen) return;

    function closeOutside(event) {
      if (!barPickerRef.current?.contains(event.target)) {
        setBarPickerOpen(false);
      }
    }

    function closeOnEscape(event) {
      if (event.key === "Escape") {
        setBarPickerOpen(false);
        barButtonRef.current?.focus();
      }
    }

    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("keydown", closeOnEscape);

    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [barPickerOpen]);

  const roleLabels = {
    owner: "Proprietario",
    manager: "Responsabile",
    staff: "Dipendente",
  };

  const accountRole =
    user?.is_global_admin === true ||
    activeBar?.is_global_admin === true
      ? "Amministratore globale"
      : roleLabels[activeBar?.role] ?? "Ruolo non disponibile";

  const [selectedYear, selectedMonth] = month.split("-").map(Number);

  const firstYear = Math.min(2026, selectedYear);
  const lastYear = Math.max(new Date().getFullYear(), selectedYear) + 6;
  const years = Array.from(
    { length: lastYear - firstYear + 1 },
    (_, index) => firstYear + index
  );

  function selectMonth(year, monthIndex) {
    const nextMonth = String(monthIndex + 1).padStart(2, "0");
    setMonth(`${year}-${nextMonth}`);
    setMonthPickerOpen(false);
    setYearPickerOpen(false);
    monthButtonRef.current?.focus();
  }

  return (
    <aside className={`sidebar ${mobileMenuOpen ? "mobile-menu-open" : ""}`}>
      <div className="sidebar-logo">
        <button
          type="button"
          className="mobile-menu-toggle"
          ref={mobileMenuButtonRef}
          aria-label={mobileMenuOpen ? "Chiudi menu" : "Apri menu"}
          aria-expanded={mobileMenuOpen}
          aria-controls="sidebar-navigation"
          onClick={() => setMobileMenuOpen(open => !open)}
        >
          <SidebarIcon name={mobileMenuOpen ? "close" : "menu"} />
        </button>
        <div className="logo-icon"><SidebarIcon name="coffee" /></div>
        <div className="logo-text">BarManager</div>
        <div className="logo-sub">Gestione margini</div>
      </div>

      <nav
        id="sidebar-navigation"
        className="sidebar-nav"
        onClick={(event) => {
          if (event.target.closest("a")) {
            setMobileMenuOpen(false);
          }
        }}
      >
        {(canViewDashboard || canViewInvoices) && (
          <div className="nav-label">Principale</div>
        )}

        {canViewDashboard && (
        <NavLink
          to="/dashboard"
          className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}
        >
          <span className="nav-icon"><SidebarIcon name="dashboard" /></span>
          Dashboard
        </NavLink>
        )}

        {canViewInvoices && <NavLink
          to="/invoices"
          className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}
        >
          <span className="nav-icon"><SidebarIcon name="invoice" /></span>
          Fatture

          {pendingInvoices > 0 && (
            <span className="nav-badge">{pendingInvoices}</span>
          )}
        </NavLink>}

        {canAccessUpload && <div className="nav-label">Documenti</div>}

        {canAccessUpload && <NavLink
          to="/upload"
          className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}
        >
          <span className="nav-icon"><SidebarIcon name="upload" /></span>
          Caricamenti
        </NavLink>}

        {canViewCashClosures && cashClosureNavigationEnabled && (
          <>
            <div className="nav-label">Chiusure di cassa</div>
            <NavLink
              to="/cash-closures/review"
              className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}
            >
              <span className="nav-icon"><SidebarIcon name="review" /></span>
              Da verificare
            </NavLink>
            {<NavLink
              to="/cash-closures/history"
              className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}
            >
              <span className="nav-icon"><SidebarIcon name="history" /></span>
              Storico
            </NavLink>}
          </>
        )}
      </nav>

      <div className="sidebar-bottom">
        <div className="sidebar-account">
          <div className="sidebar-user">
            <span className="sidebar-user-label">
              Utente collegato
            </span>
            <div className="sidebar-user-email">
              {user?.email ?? "Email non disponibile"}
            </div>
            <div className="sidebar-user-role">
              {accountRole}
            </div>
          </div>
          <span id="active-bar-label">Bar attivo</span>

          <div className="bar-picker" ref={barPickerRef}>
            <button
              id="active-bar"
              ref={barButtonRef}
              type="button"
              className="bar-picker-trigger"
              aria-labelledby="active-bar-label active-bar-name"
              aria-expanded={barPickerOpen}
              aria-controls="active-bar-options"
              onClick={() => {
                setMonthPickerOpen(false);
                setYearPickerOpen(false);
                setBarPickerOpen(open => !open);
              }}
            >
              <span id="active-bar-name">{activeBar.name}</span>
              <span aria-hidden="true">
                {barPickerOpen ? "▴" : "▾"}
              </span>
            </button>

            <div
              id="active-bar-options"
              className="bar-picker-options"
              role="group"
              aria-label="Bar disponibili"
              hidden={!barPickerOpen}
            >
              {bars.map((bar) => (
                <button
                  key={bar.id}
                  type="button"
                  className="bar-picker-option"
                  aria-pressed={bar.id === activeBar.id}
                  data-bar-id={bar.id}
                  onClick={() => {
                    setBarPickerOpen(false);
                    barButtonRef.current?.focus();
                    if (bar.id !== activeBar.id) {
                      onSelectBar(String(bar.id));
                    }
                  }}
                >
                  <span>{bar.name}</span>
                  {bar.id === activeBar.id && (
                    <span aria-hidden="true">✓</span>
                  )}
                </button>
              ))}
            </div>
          </div>

          <button
            type="button"
            className="sidebar-logout"
            onClick={onLogout}
          >
            <span aria-hidden="true"><SidebarIcon name="logout" /></span>
            Esci
          </button>
        </div>
        <div className="month-selector">
          <button
            type="button"
            className="month-nav-btn"
            aria-label="Mese precedente"
            onClick={(event) => {
              if (event.detail > 0) {
                event.currentTarget.blur();
              }
              setMonth(shiftMonth(month, -1));
            }}
          >
            <SidebarIcon name="left" />
          </button>

          <div className="month-picker-wrapper" ref={monthPickerRef}>
           <button
  type="button"
  className="month-label month-label-button"
  ref={monthButtonRef}
  aria-expanded={monthPickerOpen}
  aria-controls={monthPickerOpen ? "month-picker-options" : undefined}
  onClick={() => {
    setBarPickerOpen(false);
    setYearPickerOpen(false);
    setMonthPickerOpen(value => !value);
  }}
>
  {formatMonthLabel(month)}
</button>

            {monthPickerOpen ? (
              <div className="month-picker-popover"
                   id="month-picker-options"
                   role="group"
                   aria-label="Seleziona mese e anno">
                <div className="month-picker-years">
                  <label id="month-year-label">Seleziona anno</label>

                  <button
                    type="button"
                    ref={yearButtonRef}
                    className="month-picker-year-select"
                    aria-labelledby="month-year-label month-year-value"
                    aria-expanded={yearPickerOpen}
                    aria-controls={yearPickerOpen ? "month-year-options" : undefined}
                    onClick={() => setYearPickerOpen(open => !open)}
                  >
                    <span id="month-year-value">{selectedYear}</span>
                    <span aria-hidden="true">
                      {yearPickerOpen ? "▴" : "▾"}
                    </span>
                  </button>

                  {yearPickerOpen && (
                    <div
                      id="month-year-options"
                      className="month-year-options"
                      ref={yearListRef}
                      role="group"
                      aria-label="Anni disponibili"
                    >
                      {years.map(year => (
                        <button
                          key={year}
                          type="button"
                          className="month-year-option"
                          aria-pressed={year === selectedYear}
                          onClick={() => {
                            setMonth(
                              `${year}-${String(selectedMonth).padStart(2, "0")}`
                            );
                            setYearPickerOpen(false);
                            yearButtonRef.current?.focus();
                          }}
                        >
                          <span>{year}</span>
                          {year === selectedYear && (
                            <span aria-hidden="true">✓</span>
                          )}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div className="month-picker-grid">
                  {MONTHS.map((monthName, index) => (
                    <button
                      key={monthName}
                      type="button"
                      className={`month-picker-month ${
                        index + 1 === selectedMonth ? "active" : ""
                      }`}
                      aria-label={monthName}
                      aria-pressed={index + 1 === selectedMonth}
                      onClick={() => selectMonth(selectedYear, index)}
                    >
                      {monthName.slice(0, 3)}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}
          </div>

          <button
            type="button"
            className="month-nav-btn"
            aria-label="Mese successivo"
            onClick={(event) => {
              if (event.detail > 0) {
                event.currentTarget.blur();
              }
              setMonth(shiftMonth(month, 1));
            }}
          >
            <SidebarIcon name="right" />
          </button>
        </div>
      </div>
    </aside>
  );
}
