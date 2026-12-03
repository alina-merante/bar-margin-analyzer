
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import AlertBanner from "../components/AlertBanner.jsx";
import CameraCapture from "../components/CameraCapture.jsx";
import { useProtectedFiles } from "../ApiContext";
import {
  getCalendarDate,
  getInvoiceDateStatus,
  getInvoiceRemainingAmount,
  isInvoiceArrearsBeforeMonth,
  isInvoiceInDueMonth,
  isInvoiceOverdue,
  isInvoiceUnpaid,
  isInvoiceUrgent,
} from "../invoiceDateStatus";
import {
  countInvoicesByCategory,
  filterInvoiceList,
  } from "../invoiceCollections";
import { extractApiErrorMessage } from "../apiErrors";
import { validateInvoiceAmounts, validateInvoiceDates } from "../invoiceValidation";

function formatEuro(value) {
  return new Intl.NumberFormat("it-IT", {
    style: "currency",
    currency: "EUR",
    useGrouping: "always",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number(value) || 0);
}

function formatDate(value) {
  if (!value) return "-";

  const date = getCalendarDate(value);
  if (!date) return "-";

  return new Intl.DateTimeFormat("it-IT", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  }).format(date);
}

function formatMonthHuman(month) {
  if (!month) return "-";

  const [year, monthNum] = month.split("-").map(Number);

  return new Intl.DateTimeFormat("it-IT", {
    month: "long",
    year: "numeric",
  }).format(new Date(year, monthNum - 1, 1));
}

function normalizeSearchText(value = "") {
  return String(value)
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9\s]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function getCategoryIcon(category = "") {
  const lower = category.toLowerCase();

  if (lower.includes("caff")) return "☕";
  if (lower.includes("latte") || lower.includes("lattiero")) return "🥛";
  if (lower.includes("dolci") || lower.includes("pane") || lower.includes("pastic")) {
    return "🥐";
  }
  if (lower.includes("bevande")) return "🍹";
  if (lower.includes("serviz") || lower.includes("manutenz")) return "🛠️";
  if (lower.includes("utenz") || lower.includes("energia") || lower.includes("luce")) {
    return "💡";
  }

  return "🧾";
}

function getCategoryTone(category = "") {
  const lower = category.toLowerCase();

  if (lower.includes("caff")) return "caffe";
  if (lower.includes("latte") || lower.includes("lattiero")) return "latte";
  if (lower.includes("dolci") || lower.includes("pane") || lower.includes("pastic")) {
    return "dolci";
  }
  if (lower.includes("bevande") || lower.includes("soft")) return "bevande";
  if (lower.includes("serviz") || lower.includes("manutenz")) return "servizi";
  if (
    lower.includes("utenz") ||
    lower.includes("serviz") ||
    lower.includes("energia") ||
    lower.includes("luce") ||
    lower.includes("gas")
  ) {
    return "utenze";
  }

  return "altro";
}

function getCategoryCardIcon(category = "") {
  return getCategoryTone(category) === "altro" ? "📦" : getCategoryIcon(category);
}

function getCategoryLabel(invoice, knownCategories = []) {
  const category = invoice.category?.trim();
  if (category) return category;

  const supplier = normalizeSearchText(invoice.supplier || "");
  const invoiceNumber = normalizeSearchText(invoice.invoice_number || "");

  const matchedKnownCategory = knownCategories.find((item) => {
    const normalizedCategory = normalizeSearchText(item);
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
    return "Caffè";
  }

  if (supplier.includes("caff") || supplier.includes("vergnano") || supplier.includes("torrefazione")) {
    return "Caffè";
  }
  if (supplier.includes("latte") || supplier.includes("lattiero")) return "Latticini";
  if (supplier.includes("dolci") || supplier.includes("pane") || supplier.includes("pastic")) {
    return "Pasticceria";
  }
  if (supplier.includes("bevande") || supplier.includes("drink") || supplier.includes("birra") || supplier.includes("wine")) {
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

  return "Altro";
}

function getInvoiceNumberDisplay(invoiceNumber) {
  const value = String(invoiceNumber || "").trim();
  if (!value) return "-";
  if (/^AUTO-\d+/i.test(value)) return "-";
  return value;
}

function getInvoiceDocumentUrl(invoice) {
  const rawUrl =
    invoice?.file_url ||
    invoice?.document_url ||
    invoice?.document_path ||
    invoice?.url ||
    "";

  return rawUrl;
}

const EMPTY_MANUAL_FORM = {
  supplier: "",
  invoice_number: "",
  issue_date: "",
  due_date: "",
  category: "",
  total: "",
  vat: "",
};

const PAYMENT_METHOD_LABELS = {
  bank_transfer: "Bonifico",
  check: "Assegno",
  cash: "Contanti",
  card: "Carta",
};

export default function InvoicesPage({
  month,
  setMonth,
  invoices = [],
  invoiceCategories = [],
  invoiceReconciliationMessage,
  handleLoadTransactionCandidates,
  handleReconcileTransaction,
  handleLoadInvoicePayments,
  handleUnlinkInvoicePayment,
  invoiceUploadMessage,
  invoiceUploadError,
  dismissUploadFeedback,
  handleDeleteInvoice,
  invoiceDeleteError,
  handleCreateManualInvoice,
  handleInvoiceDocumentUpload,
}) {
  const [statusFilter, setStatusFilter] = useState("all");
  const [supplierSearch, setSupplierSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [manualOpen, setManualOpen] = useState(false);
  const [selectedInvoice, setSelectedInvoice] = useState(null);
  const [invoiceToDelete, setInvoiceToDelete] = useState(null);

  const invoicePreviewRef = useRef(null);
  const [reconciliationInvoice, setReconciliationInvoice] = useState(null);
  const [reconciliationData, setReconciliationData] = useState(null);
  const [reconciliationLoading, setReconciliationLoading] = useState(false);
  const [reconciliationError, setReconciliationError] = useState("");
  const [candidateToConfirm, setCandidateToConfirm] = useState(null);
  const [reconciliationSaving, setReconciliationSaving] = useState(false);
  const reconciliationRequestRef = useRef(0);
  const [paymentsInvoice, setPaymentsInvoice] = useState(null);
  const [paymentsData, setPaymentsData] = useState(null);
  const [paymentsLoading, setPaymentsLoading] = useState(false);
  const [paymentsError, setPaymentsError] = useState("");
  const paymentsRequestRef = useRef(0);
  const [paymentToUnlink, setPaymentToUnlink] = useState(null);
  const [unlinkSaving, setUnlinkSaving] = useState(false);
  const [unlinkError, setUnlinkError] = useState("");
  const [unlinkSuccess, setUnlinkSuccess] = useState("");
  const [categoryDropdownOpen, setCategoryDropdownOpen] = useState(false);
  const [categorySearch, setCategorySearch] = useState("");
  const [draftCategoryFilter, setDraftCategoryFilter] = useState("");
  const categoryPopoverRef = useRef(null);
  const invoiceTableRef = useRef(null);

  const [searchParams, setSearchParams] = useSearchParams();

useEffect(() => {
  const tab = searchParams.get("tab");
  if (tab === "overdue") {
    setStatusFilter("overdue");
  } else if (tab === "year-overdue") {
    setStatusFilter("year-overdue");
  }
}, [searchParams]);

  useEffect(() => {
    if (!selectedInvoice) return undefined;

    function handlePreviewPointerDown(event) {
      if (!invoicePreviewRef.current?.contains(event.target)) {
        setSelectedInvoice(null);
      }
    }

    function handlePreviewKeyDown(event) {
      if (event.key === "Escape") {
        setSelectedInvoice(null);
      }
    }

    document.addEventListener("pointerdown", handlePreviewPointerDown);
    document.addEventListener("keydown", handlePreviewKeyDown);

    return () => {
      document.removeEventListener("pointerdown", handlePreviewPointerDown);
      document.removeEventListener("keydown", handlePreviewKeyDown);
    };
  }, [selectedInvoice]);

  useEffect(() => {
    setSelectedInvoice(null);
  }, [statusFilter, categoryFilter, supplierSearch, searchParams]);

  useEffect(() => {
    if (!categoryDropdownOpen) return undefined;

    function handlePointerDown(event) {
      if (!categoryPopoverRef.current?.contains(event.target)) {
        setCategoryDropdownOpen(false);
      }
    }

    document.addEventListener("mousedown", handlePointerDown);

    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
    };
  }, [categoryDropdownOpen]);

  useEffect(() => {
    if (categoryDropdownOpen) {
      setDraftCategoryFilter(categoryFilter);
    }
  }, [categoryDropdownOpen, categoryFilter]);

  const [manualForm, setManualForm] = useState(EMPTY_MANUAL_FORM);
  const [manualError, setManualError] = useState("");
  const [manualSaving, setManualSaving] = useState(false);

  function updateManualForm(field, value) {
    setManualForm((prev) => ({
      ...prev,
      [field]: value,
    }));

    if (manualError) setManualError("");
  }

  function closeManualModal() {
    if (manualSaving) return;

    setManualOpen(false);
    setManualError("");
    setManualForm(EMPTY_MANUAL_FORM);
  }

  function closeInvoicePreview() {
    setSelectedInvoice(null);
  }

  async function openReconciliation(invoice) {
    closePaymentsManager();
    const requestId = reconciliationRequestRef.current + 1;
    reconciliationRequestRef.current = requestId;
    setReconciliationInvoice(invoice);
    setReconciliationData(null);
    setCandidateToConfirm(null);
    setReconciliationError("");
    setReconciliationLoading(true);

    try {
      const result = await handleLoadTransactionCandidates(invoice.id);
      if (reconciliationRequestRef.current === requestId) {
        setReconciliationData(result);
      }
    } catch (error) {
      if (reconciliationRequestRef.current === requestId) {
        setReconciliationError(error.message || "Impossibile caricare i movimenti candidati.");
      }
    } finally {
      if (reconciliationRequestRef.current === requestId) {
        setReconciliationLoading(false);
      }
    }
  }

  async function openPaymentsManager(invoice) {
    const requestId = paymentsRequestRef.current + 1;
    paymentsRequestRef.current = requestId;
    setPaymentsInvoice(invoice);
    setPaymentsData(null);
    setPaymentsError("");
    setPaymentToUnlink(null);
    setUnlinkError("");
    setUnlinkSuccess("");
    setPaymentsLoading(true);

    try {
      const result = await handleLoadInvoicePayments(invoice.id);
      if (paymentsRequestRef.current === requestId) setPaymentsData(result);
    } catch (error) {
      if (paymentsRequestRef.current === requestId) {
        setPaymentsError(error.message || "Impossibile caricare i pagamenti.");
      }
    } finally {
      if (paymentsRequestRef.current === requestId) setPaymentsLoading(false);
    }
  }

  async function confirmUnlinkPayment() {
    if (!paymentsInvoice || !paymentToUnlink || unlinkSaving) return;

    const invoiceId = paymentsInvoice.id;
    const requestId = paymentsRequestRef.current;
    setUnlinkSaving(true);
    setUnlinkError("");
    setUnlinkSuccess("");
    try {
      await handleUnlinkInvoicePayment(invoiceId, paymentToUnlink.link_id);
      if (paymentsRequestRef.current !== requestId) return;
      setPaymentToUnlink(null);
      setUnlinkSuccess("Pagamento scollegato dalla fattura.");
      try {
        setPaymentsData(await handleLoadInvoicePayments(invoiceId));
      } catch (error) {
        setPaymentsError(error.message || "Impossibile aggiornare i pagamenti.");
      }
    } catch (error) {
      if (paymentsRequestRef.current === requestId) {
        setUnlinkError(error.message || "Scollegamento non riuscito.");
      }
    } finally {
      setUnlinkSaving(false);
    }
  }

  function closePaymentsManager() {
    if (unlinkSaving) return;
    paymentsRequestRef.current += 1;
    setPaymentToUnlink(null);
    setUnlinkError("");
    setUnlinkSuccess("");
    setPaymentsInvoice(null);
    setPaymentsData(null);
    setPaymentsError("");
    setPaymentsLoading(false);
  }

  useEffect(() => {
    if (!paymentsInvoice) return undefined;

    function handleKeyDown(event) {
      if (event.key !== "Escape" || unlinkSaving) return;
      if (paymentToUnlink) {
        setPaymentToUnlink(null);
        setUnlinkError("");
      } else {
        closePaymentsManager();
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [paymentsInvoice, paymentToUnlink, unlinkSaving]);

  function closeReconciliation() {
    if (reconciliationSaving) return;
    dismissReconciliation();
  }

  function dismissReconciliation() {
    reconciliationRequestRef.current += 1;
    setReconciliationInvoice(null);
    setReconciliationData(null);
    setCandidateToConfirm(null);
    setReconciliationError("");
  }

  async function confirmReconciliation() {
    if (!reconciliationInvoice || !candidateToConfirm || reconciliationSaving) return;

    setReconciliationSaving(true);
    setReconciliationError("");
    try {
      await handleReconcileTransaction(reconciliationInvoice.id, candidateToConfirm.id);
      const invoice = reconciliationInvoice;
      dismissReconciliation();
      await openPaymentsManager(invoice);
    } catch (error) {
      setReconciliationError(error.message || "Riconciliazione non riuscita.");
    } finally {
      setReconciliationSaving(false);
    }
  }

  useEffect(() => {
    if (!reconciliationInvoice || reconciliationSaving) return undefined;

    function handleEscape(event) {
      if (event.key !== "Escape" || reconciliationSaving) return;
      reconciliationRequestRef.current += 1;
      setReconciliationInvoice(null);
      setReconciliationData(null);
      setCandidateToConfirm(null);
      setReconciliationError("");
    }

    document.addEventListener("keydown", handleEscape);
    return () => document.removeEventListener("keydown", handleEscape);
  }, [reconciliationInvoice, reconciliationSaving]);

  function scrollToInvoicesTable() {
    requestAnimationFrame(() => {
      invoiceTableRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    });
  }

  async function submitManualInvoice() {
    if (!manualForm.issue_date.trim()) {
      setManualError("Inserisci una data fattura valida con anno a quattro cifre.");
      return;
    }

    if (!manualForm.due_date.trim()) {
      setManualError("Inserisci una data di scadenza valida con anno a quattro cifre.");
      return;
    }

    const dateError = validateInvoiceDates(manualForm.issue_date, manualForm.due_date);
    if (dateError) {
      setManualError(dateError);
      return;
    }

    const requiredFields = [
      "supplier",
      "invoice_number",
      "issue_date",
      "due_date",
      "category",
      "total",
      "vat",
    ];

    const hasEmptyFields = requiredFields.some(
      (field) => !String(manualForm[field] || "").trim()
    );

    if (hasEmptyFields) {
      setManualError("Compila tutti i campi prima di salvare la fattura.");
      return;
    }

    const amountError = validateInvoiceAmounts(manualForm.total, manualForm.vat);
    if (amountError) {
      setManualError(amountError);
      return;
    }

    // Non richiediamo più la data di emissione: la scadenza è la data principale

    if (!handleCreateManualInvoice) {
      setManualError("Funzione di salvataggio manuale non collegata.");
      return;
    }

    try {
      setManualSaving(true);
      setManualError("");

      await handleCreateManualInvoice({
        supplier: manualForm.supplier.trim(),
        invoice_number: manualForm.invoice_number.trim(),
        issue_date: manualForm.issue_date,
        due_date: manualForm.due_date,
        category: manualForm.category.trim(),
        total: Number(manualForm.total),
        vat: Number(manualForm.vat),
      });

      setMonth?.(manualForm.due_date.slice(0, 7));
      setStatusFilter("all");
      setCategoryFilter("");
      setSupplierSearch("");
      setSearchParams((currentParams) => {
        const nextParams = new URLSearchParams(currentParams);
        nextParams.delete("tab");
        return nextParams;
      }, { replace: true });
      setManualForm(EMPTY_MANUAL_FORM);
      setManualOpen(false);
    } catch (err) {
      console.error(err);
      setManualError(
        extractApiErrorMessage(err?.message) || "Errore durante il salvataggio della fattura."
      );
    } finally {
      setManualSaving(false);
    }
  }

  const selectedYear = month?.slice(0, 4) || String(new Date().getFullYear());
  const today = new Date();

  const currentMonthInvoices = useMemo(() => {
    return invoices.filter((invoice) => isInvoiceInDueMonth(invoice, month));
  }, [invoices, month]);

  const arrearsInvoices = invoices.filter((invoice) =>
    isInvoiceArrearsBeforeMonth(invoice, month, today)
  );

  const invoicesForView = statusFilter === "year-overdue"
    ? arrearsInvoices
    : currentMonthInvoices;

  const monthPaidInvoices = currentMonthInvoices.filter(
    (invoice) => getInvoiceDateStatus(invoice, today) === "paid"
  );
  const monthDueInvoices = currentMonthInvoices.filter(isInvoiceUnpaid);
  const monthOverdueInvoices = currentMonthInvoices.filter((invoice) =>
    isInvoiceOverdue(invoice, today) && isInvoiceUnpaid(invoice)
  );

  // Importi totali sempre del mese corrente (per le cornici KPI)
  const monthTotalAmount = currentMonthInvoices.reduce(
    (sum, invoice) => sum + (Number(invoice.total) || 0),
    0
  );

  const monthPaidAmount = monthPaidInvoices.reduce(
    (sum, invoice) => sum + (Number(invoice.total) || 0),
    0
  );

  const monthDueAmount = monthDueInvoices.reduce(
    (sum, invoice) => sum + getInvoiceRemainingAmount(invoice),
    0
  );

  const monthOverdueAmount = monthOverdueInvoices.reduce(
    (sum, invoice) => sum + getInvoiceRemainingAmount(invoice),
    0
  );

  const arrearsTotal = arrearsInvoices.reduce(
    (sum, invoice) => sum + getInvoiceRemainingAmount(invoice),
    0
  );

  const knownCategoryNames = useMemo(() => {
    return invoiceCategories
      .map((category) => category?.name?.trim())
      .filter(Boolean)
      .sort((a, b) => a.localeCompare(b, "it"));
  }, [invoiceCategories]);

  // Contatori dei filtri: categoria e fornitore,
  // indipendenti dallo stato attualmente selezionato.
  const countForStatus = (source, status) =>
    filterInvoiceList(source, {
      supplierSearch,
      statusFilter: status,
      categoryFilter,
      month,
      today,
      categoryForInvoice: (invoice) =>
        getCategoryLabel(invoice, knownCategoryNames),
    }).length;

  const statusCounts = {
    all: countForStatus(currentMonthInvoices, "all"),
    paid: countForStatus(currentMonthInvoices, "paid"),
    due: countForStatus(currentMonthInvoices, "due"),
    overdue: countForStatus(currentMonthInvoices, "overdue"),
    arrears: countForStatus(arrearsInvoices, "year-overdue"),
  };

  const allVisibleInvoices = filterInvoiceList(invoicesForView, {
    supplierSearch,
    statusFilter,
    categoryFilter: "",
    month,
    today,
    categoryForInvoice: (invoice) =>
      getCategoryLabel(invoice, knownCategoryNames),
  });

  const categoryOptions = useMemo(() => {
    const counts = new Map();

    knownCategoryNames.forEach((label) => {
      counts.set(label, 0);
    });

    countInvoicesByCategory(allVisibleInvoices, (invoice) =>
      getCategoryLabel(invoice, knownCategoryNames)
    ).forEach((count, label) => {
      counts.set(label, (counts.get(label) || 0) + count);
    });

    return Array.from(counts.entries())
      .map(([label, count]) => ({
        label,
        count,
        icon: getCategoryCardIcon(label),
        tone: getCategoryTone(label),
      }))
      .sort((a, b) => a.label.localeCompare(b.label, "it"));
  }, [allVisibleInvoices, knownCategoryNames]);

  const filteredCategoryOptions = useMemo(() => {
    const normalizedSearch = categorySearch.trim().toLowerCase();
    if (!normalizedSearch) return categoryOptions;

    return categoryOptions.filter((category) =>
      category.label.toLowerCase().includes(normalizedSearch)
    );
  }, [categoryOptions, categorySearch]);

  const selectedCategoryMeta = useMemo(() => {
    return categoryOptions.find((category) => category.label === categoryFilter) || null;
  }, [categoryOptions, categoryFilter]);


  const filteredInvoices = filterInvoiceList(invoicesForView, {
      supplierSearch,
      statusFilter,
      categoryFilter,
      month,
      today,
      categoryForInvoice: (invoice) => getCategoryLabel(invoice, knownCategoryNames),
    });


  const pageSize = 10;
  const [invoicePage, setInvoicePage] = useState(1);

  useEffect(() => {
    setInvoicePage(1);
  }, [month, supplierSearch, statusFilter, categoryFilter]);

  const totalPages = Math.max(
    1, Math.ceil(filteredInvoices.length / pageSize)
  );

  const currentPage = Math.min(invoicePage, totalPages);

  useEffect(() => {
    setInvoicePage(page => Math.min(page, totalPages));
  }, [totalPages]);

  const pageStart = (currentPage - 1) * pageSize;
  const paginatedInvoices = filteredInvoices.slice(
    pageStart, pageStart + pageSize
  );

  const firstPageNumber = Math.max(
    1, Math.min(currentPage - 2, totalPages - 4)
  );

  const pageNumbers = Array.from(
    { length: Math.min(5, totalPages) },
    (_, index) => firstPageNumber + index
  );

  function changeInvoicePage(page) {
    setInvoicePage(Math.max(1, Math.min(page, totalPages)));
    scrollToInvoicesTable();
  }

  const selectedInvoiceRawUrl = getInvoiceDocumentUrl(selectedInvoice);
  const protectedInvoice = useProtectedFiles([selectedInvoiceRawUrl]);
  const selectedInvoiceDocumentUrl = protectedInvoice.urls[0];
  const selectedInvoiceIsImage = /\.(jpg|jpeg|png|webp)($|[?#])/i.test(selectedInvoiceRawUrl);
  const selectedInvoicePreviewUrl = selectedInvoiceDocumentUrl && /\.pdf$/i.test(selectedInvoiceRawUrl)
    ? `${selectedInvoiceDocumentUrl}#toolbar=0&navpanes=0&scrollbar=1&view=FitH`
    : selectedInvoiceDocumentUrl;

  return (
    <main className="main invoices-dashboard-page">
      <section className="invoices-dashboard-header">
        <div>
          <h1 className="invoices-dashboard-title">Fatture 🧾</h1>
          <p className="invoices-dashboard-subtitle">
            {statusFilter === "year-overdue" ? (
              `Arretrati ${selectedYear} · ${statusCounts.arrears} fatture`
            ) : (
              formatMonthHuman(month)
            )}
          </p>
        </div>

        <div className="invoices-dashboard-actions">
          <button
            type="button"
            className="invoice-manual-btn"
            onClick={() => setManualOpen(true)}
          >
            ✏️ Inserisci manuale
          </button>

          <label className="invoice-upload-btn">
            ⬆️ Carica fattura
            <input
              type="file"
              accept=".pdf,.jpg,.jpeg,.png,.xml"
              hidden
              onChange={(event) => {
                const file = event.target.files?.[0];

                if (file && handleInvoiceDocumentUpload) {
                  handleInvoiceDocumentUpload(file);
                }

                event.target.value = "";
              }}
            />
          </label>
          {handleInvoiceDocumentUpload && <CameraCapture
            className="invoice-upload-btn"
            label="Scatta foto fattura"
            onCapture={handleInvoiceDocumentUpload}
          />}
        </div>
      </section>

      <section className="invoice-kpi-grid">
        <article className="invoice-kpi-card">
          <div className="invoice-kpi-label">Totale fatture</div>
          <div className="invoice-kpi-value">{formatEuro(monthTotalAmount)}</div>
          <span className="invoice-kpi-pill blue">
            {currentMonthInvoices.length} documenti
          </span>
        </article>

        <article className="invoice-kpi-card">
          <div className="invoice-kpi-label">Pagate</div>
          <div className="invoice-kpi-value">{formatEuro(monthPaidAmount)}</div>
          <span className="invoice-kpi-pill green">✓ {monthPaidInvoices.length} fatture</span>
        </article>

        <article className="invoice-kpi-card">
          <div className="invoice-kpi-label">Da pagare</div>
          <div className="invoice-kpi-value">{formatEuro(monthDueAmount)}</div>
          {monthDueInvoices.length ? (
            <span className="invoice-kpi-pill yellow">⏰ {monthDueInvoices.length} fatture</span>
          ) : (
            <span className="invoice-kpi-pill green">✓ Nessuna fattura da pagare</span>
          )}
        </article>

        <article className="invoice-kpi-card dark">
          <div className="invoice-kpi-label">Di cui scadute</div>
          <div className="invoice-kpi-value">{formatEuro(monthOverdueAmount)}</div>
          <span className={`invoice-kpi-pill ${monthOverdueInvoices.length ? "red" : "green"}`}>
            {monthOverdueInvoices.length ? "⚠ Pagamento urgente" : "✓ Nessuna fattura scaduta"}
          </span>
        </article>

        <article
          className={`invoice-kpi-card overdue ${arrearsInvoices.length ? "has-arrears" : "clear"}`}
          style={{ cursor: "pointer" }}
          onClick={() => {
            setStatusFilter("year-overdue");
            setCategoryFilter("");
          }}
        >
          <div className="invoice-kpi-label">Arretrati {selectedYear}</div>
          <div className="invoice-kpi-value">{formatEuro(arrearsTotal)}</div>
          {arrearsInvoices.length ? (
            <span className="invoice-kpi-pill red">
              ⚠ {arrearsInvoices.length} fatture
            </span>
          ) : (
            <span className="invoice-kpi-pill green">✓ Nessun arretrato</span>
          )}
        </article>
      </section>

      <section className="invoice-filters-row">
        <button
          type="button"
          className={`invoice-status-filter ${statusFilter === "all" ? "active" : ""}`}
          onClick={() => {
            setStatusFilter("all");
          }}
        >
          Tutte ({statusCounts.all})
        </button>

        <button
          type="button"
          className={`invoice-status-filter ${statusFilter === "paid" ? "active" : ""}`}
          onClick={() => {
            setStatusFilter("paid");
          }}
        >
          Pagate ({statusCounts.paid})
        </button>

        <button
          type="button"
          className={`invoice-status-filter ${statusFilter === "due" ? "active" : ""}`}
          onClick={() => {
            setStatusFilter("due");
          }}
        >
          Da pagare ({statusCounts.due})
        </button>

        <button
          type="button"
          className={`invoice-status-filter ${
            statusFilter === "overdue" ? "active danger" : ""
          }`}
          onClick={() => {
            setStatusFilter("overdue");
          }}
        >
          Scadute ({statusCounts.overdue})
        </button>

        <div className="invoice-category-filter-bar">
          <div className="invoice-category-dropdown-wrapper" ref={categoryPopoverRef}>
            <button
              type="button"
              className={`invoice-status-filter invoice-category-dropdown-btn ${categoryDropdownOpen ? "open" : ""}`}
              onClick={() => setCategoryDropdownOpen((open) => !open)}
            >

              <span className="invoice-category-dropdown-btn-label">
                {selectedCategoryMeta?.label || "Categoria"}
              </span>
              <span className="invoice-category-dropdown-btn-arrow">▼</span>
            </button>

            {categoryDropdownOpen ? (
              <div className="invoice-category-popover-menu">
                <div className="invoice-category-popover-header">
                  <div>
                    <div className="invoice-category-popover-title">Seleziona categoria</div>
                    <div className="invoice-category-popover-subtitle">
                      {filteredInvoices.length} fatture trovate
                    </div>
                  </div>

                  <div className="invoice-category-search-wrap">
                    <span>🔍</span>
                    <input
                      type="text"
                      value={categorySearch}
                      onChange={(event) => setCategorySearch(event.target.value)}
                      placeholder="Cerca categoria..."
                    />
                  </div>
                </div>

                <div className="invoice-category-grid">
                  {!categorySearch.trim() && (
                    <button
                      type="button"
                      aria-pressed={!draftCategoryFilter}
                      className={`invoice-category-card ${!draftCategoryFilter ? "active" : ""}`}
                      onClick={() => setDraftCategoryFilter("")}
                    >
                      <span className="invoice-category-radio" aria-hidden="true" />
                      <span className="invoice-category-card-name">Tutte le categorie</span>
                      <span className="invoice-category-card-count">
                        {allVisibleInvoices.length}
                      </span>
                    </button>
                  )}
                  {filteredCategoryOptions.length ? (
                    filteredCategoryOptions.map((category) => (
                      <button
                        key={category.label}
                        type="button"
                        aria-pressed={draftCategoryFilter === category.label}
                        className={`invoice-category-card ${category.tone} ${
                          draftCategoryFilter === category.label ? "active" : ""
                        }`}
                        onClick={() => setDraftCategoryFilter(category.label)}
                      >
                        <span className="invoice-category-radio" aria-hidden="true" />
                        <span className="invoice-category-card-name">{category.label}</span>
                        <span className="invoice-category-card-count">
                          {category.count}
                        </span>
                      </button>
                    ))
                  ) : (
                    <div className="invoice-category-empty-state">
                      Nessuna categoria compatibile con la ricerca.
                    </div>
                  )}
                </div>

                <div className="invoice-category-popover-footer">
                  <button
                    type="button"
                    className="invoice-category-reset-btn"
                    onClick={() => {
                      setCategoryFilter("");
                      setDraftCategoryFilter("");
                      setCategorySearch("");
                      setCategoryDropdownOpen(false);
                    }}
                  >
                    ✕ Reset filtro
                  </button>

                  <button
                    type="button"
                    className="invoice-category-apply-btn"
                    onClick={() => {
                      setCategoryFilter(draftCategoryFilter);
                      setCategoryDropdownOpen(false);
                      scrollToInvoicesTable();
                    }}
                  >
                    Applica
                  </button>
                </div>
              </div>
            ) : null}
          </div>

          <div className="invoice-search-box">
            🔍
            <input
              value={supplierSearch}
              onChange={(event) => setSupplierSearch(event.target.value)}
              placeholder="Cerca fornitore..."
            />
          </div>
        </div>

        <button
          type="button"
          className={`invoice-status-filter ${
            statusFilter === "year-overdue" ? "active danger" : ""
          }`}
          onClick={() => {
            setStatusFilter("year-overdue");
          }}
        >
          Arretrati {selectedYear} ({statusCounts.arrears})
        </button>

      </section>

      {invoiceUploadMessage ? (
        <AlertBanner
          variant="success"
          onClose={() => dismissUploadFeedback?.("invoiceMessage")}
        >
          {invoiceUploadMessage}
        </AlertBanner>
      ) : null}

      {invoiceReconciliationMessage ? (
        <p className="upload-feedback success" role="status">{invoiceReconciliationMessage}</p>
      ) : null}

      {invoiceUploadError ? (
        <AlertBanner
          variant={invoiceUploadError.variant}
          title={invoiceUploadError.title}
          onClose={() => dismissUploadFeedback?.("invoiceError")}
        >
          {invoiceUploadError.message}
        </AlertBanner>
      ) : null}

      {invoiceDeleteError ? (
        <p className="upload-feedback error">{invoiceDeleteError}</p>
      ) : null}

      <section className="invoice-modern-table-card" ref={invoiceTableRef}>
        <div className="invoice-clean-table-head">
          <div>FORNITORE</div>
          <div>N° FATTURA</div>
          <div>SCADENZA</div>
          <div>CATEGORIA</div>
          <div>TOTALE</div>
          <div>VISUALIZZA</div>
          <div>PAGAMENTO</div>
          <div>ELIMINA</div>
        </div>

        {filteredInvoices.length ? (
          paginatedInvoices.map((invoice) => {
            const status = getInvoiceDateStatus(invoice, today);
            const linkedAmount = Number(invoice.linked_amount) || 0;
            const remainingAmount = getInvoiceRemainingAmount(invoice);
            const isPartiallyPaid = linkedAmount > 0 && remainingAmount > 0;
            const urgent = status === "due" && isInvoiceUrgent(invoice, today);

            return (
              <div className={`invoice-clean-table-row ${status}${urgent ? " urgent" : ""}`} key={invoice.id}>
                <details className="invoice-mobile-disclosure">
                  <summary
                    onPointerDown={(event) => {
                      event.currentTarget.dataset.pointerFocus = "true";
                      delete event.currentTarget.dataset.keyboardFocus;
                    }}
                    onKeyDown={(event) => {
                      delete event.currentTarget.dataset.pointerFocus;
                      event.currentTarget.dataset.keyboardFocus = "true";
                    }}
                    onBlur={(event) => {
                      delete event.currentTarget.dataset.pointerFocus;
                      delete event.currentTarget.dataset.keyboardFocus;
                    }}
                  >
                    <span className="invoice-mobile-info">
                      <strong>{invoice.supplier || "Fornitore"}</strong>
                      <small>
                        {getInvoiceNumberDisplay(invoice.invoice_number)}
                      </small>

                    </span>
                    <span className="invoice-mobile-amount">
                      <strong>{formatEuro(invoice.total)}</strong>
                      <small className={`invoice-mobile-status ${isPartiallyPaid ? "partial" : status}`}>
                        {invoice.status === "paid"
                          ? "Pagata"
                          : isPartiallyPaid
                            ? "Parzialmente pagata"
                            : status === "overdue"
                            ? "Scaduta"
                            : urgent
                              ? "In scadenza"
                              : "Da pagare"}
                      </small>
                    </span>
                    <span className="invoice-mobile-chevron"
                          aria-hidden="true">⌄</span>
                  </summary>
                </details>
                <div className="invoice-modern-supplier">{invoice.supplier || "Fornitore"}</div>

                <div className="invoice-modern-number">
                  {getInvoiceNumberDisplay(invoice.invoice_number)}
                </div>

                <div
                  className={`invoice-modern-due ${
                    statusFilter === "year-overdue" ? "invoice-modern-due-year-overdue" : ""
                  }`}
                >
                  {formatDate(invoice.due_date)}
                  {status === "overdue" ? (
                    <small className="invoice-due-status overdue">Scaduta</small>
                  ) : null}
                  {status === "due" ? (
                    <small className={`invoice-due-status due${urgent ? " urgent" : ""}`}>
                      {urgent ? "Entro 5 giorni" : "Da pagare"}
                    </small>
                  ) : null}
                </div>

                <div className="invoice-modern-category">
                  <span className="invoice-category-tag">{getCategoryLabel(
                    invoice,
                    knownCategoryNames
                  )}</span>
                  <span className="invoice-expanded-due">
                    {status === "overdue" ? "Scaduta il" : "Scadenza:"}{" "}
                    {formatDate(invoice.due_date)}
                  </span>
                </div>

                <div className="invoice-modern-total">
                  <strong>{formatEuro(invoice.total)}</strong>
                </div>

                {isPartiallyPaid ? (
                  <div className="invoice-partial-progress">
                    <div className="invoice-partial-values">
                      <div>
                        <span>Già pagato</span>
                        <strong>{formatEuro(linkedAmount)}</strong>
                      </div>
                      <div>
                        <span>Da pagare</span>
                        <strong>{formatEuro(remainingAmount)}</strong>
                      </div>
                    </div>
                    <progress
                      aria-label="Percentuale fattura pagata"
                      max={100}
                      value={Math.min(100, Math.max(0,
                        linkedAmount / (linkedAmount + remainingAmount) * 100
                      ))}
                    />
                  </div>
                ) : null}

                <div className="invoice-row-actions invoice-unified-actions">
                  <div className="invoice-action-cell">
                  <button
                    type="button"
                    className="invoice-icon-btn invoice-view-action"
                    onClick={() => setSelectedInvoice(invoice)}
                    title="Visualizza fattura"
                  >
                    <svg viewBox="0 0 24 24" fill="none"
                      stroke="currentColor" strokeWidth="1.7"
                      strokeLinecap="round" strokeLinejoin="round"
                      aria-hidden="true">
                      <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" />
                      <circle cx="12" cy="12" r="3" />
                    </svg>
                    <span>Visualizza</span>
                  </button>
                </div>

                <div className="invoice-action-cell invoice-payment-cell">
                  <button
                    type="button"
                    className="invoice-reconcile-btn invoice-unified-payment-btn"
                    onClick={() => openPaymentsManager(invoice)}
                  >
                    Pagamenti
                  </button>
                </div>

                <div className="invoice-action-cell">
                  <button
                    type="button"
                    className={`invoice-icon-btn invoice-delete-action delete ${Number(invoice.linked_amount) > 0 ? "disabled" : ""}`}
                    disabled={Number(invoice.linked_amount) > 0}
                    onClick={() => setInvoiceToDelete(invoice)}
                    title={
                      Number(invoice.linked_amount) > 0
                        ? "Fattura non eliminabile: contiene pagamenti riconciliati."
                        : "Elimina fattura"
                    }
                    aria-label={
                      Number(invoice.linked_amount) > 0
                        ? "Fattura non eliminabile perché contiene pagamenti riconciliati"
                        : "Elimina fattura"
                    }
                  >
                    <svg viewBox="0 0 24 24" fill="none"
                      stroke="currentColor" strokeWidth="1.7"
                      strokeLinecap="round" strokeLinejoin="round"
                      aria-hidden="true">
                      <path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7" />
                    </svg>
                    <span>Elimina</span>
                  </button>
                </div>
                </div>
              </div>
            );
          })
        ) : (
          <p className="small-muted">Nessuna fattura disponibile con i filtri selezionati.</p>
        )}

        {filteredInvoices.length ? (
          <div className="invoice-table-footer invoice-pagination">
            <span className="invoice-pagination-summary" role="status">
              {pageStart + 1}–{Math.min(pageStart + pageSize, filteredInvoices.length)}
              {" di "}{filteredInvoices.length} fatture
            </span>

            {totalPages > 1 && (
              <nav className="invoice-pagination-controls"
                   aria-label="Paginazione fatture">

                <button type="button"
                  aria-label="Pagina precedente"
                  disabled={currentPage === 1}
                  onClick={() => changeInvoicePage(currentPage - 1)}>
                  ‹
                </button>

                {pageNumbers.map(page => (
                  <button type="button"
                    key={page}
                    aria-label={`Pagina ${page}`}
                    aria-current={page === currentPage ? "page" : undefined}
                    className={page === currentPage ? "active" : ""}
                    onClick={() => changeInvoicePage(page)}>
                    {page}
                  </button>
                ))}

                <button type="button"
                  aria-label="Pagina successiva"
                  disabled={currentPage === totalPages}
                  onClick={() => changeInvoicePage(currentPage + 1)}>
                  ›
                </button>

              </nav>
            )}
          </div>
        ) : null}
      </section>


      {invoiceToDelete && (
        <div className="invoice-delete-backdrop">
          <section
            className="invoice-delete-modal"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="invoice-delete-title"
            aria-describedby="invoice-delete-warning"
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                setInvoiceToDelete(null);
              }
            }}
          >
            <header className="invoice-delete-header">
              <h2 id="invoice-delete-title">Elimina fattura</h2>
              <button
                type="button"
                className="invoice-delete-close"
                aria-label="Chiudi"
                onClick={() => setInvoiceToDelete(null)}
              >
                ×
              </button>
            </header>

            <div className="invoice-delete-summary">
              <small>Fornitore</small>
              <strong>{invoiceToDelete.supplier || "Non indicato"}</strong>
              <small>Numero fattura</small>
              <strong>{invoiceToDelete.invoice_number || "Non indicato"}</strong>
              <small>Importo totale</small>
              <strong className="invoice-delete-total">
                {formatEuro(invoiceToDelete.total)}
              </strong>
            </div>

            <p id="invoice-delete-warning" className="invoice-delete-warning">
              L'eliminazione della fattura è definitiva e non può essere annullata.
            </p>

            <div className="invoice-delete-confirm-actions">
              <button
                type="button"
                autoFocus
                onClick={() => setInvoiceToDelete(null)}
              >
                Annulla
              </button>
              <button
                type="button"
                className="invoice-delete-confirm-button"
                onClick={() => {
                  const invoice = invoices.find(
                    (item) => item.id === invoiceToDelete.id
                  );
                  setInvoiceToDelete(null);
                  if (invoice && !(Number(invoice.linked_amount) > 0)) {
                    handleDeleteInvoice(invoice.id);
                  }
                }}
              >
                Elimina fattura
              </button>
            </div>
          </section>
        </div>
      )}

      {paymentsInvoice ? (
        <div
          className="invoice-reconciliation-backdrop"
          role="presentation"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closePaymentsManager();
          }}
        >
          <section
            className="invoice-reconciliation-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="invoice-payments-title"
          >
            <header className="invoice-reconciliation-head">
              <div>

                <h2 id="invoice-payments-title">Pagamenti fattura</h2>
                <p>
                  {paymentsInvoice.supplier || "Fornitore"} · Fattura{" "}
                  {getInvoiceNumberDisplay(paymentsInvoice.invoice_number)}
                </p>
              </div>
              <button
                type="button"
                className="invoice-reconciliation-close"
                onClick={closePaymentsManager}
                disabled={unlinkSaving}
                aria-label="Chiudi"
              >
                ✕
              </button>
            </header>

            <div className="invoice-reconciliation-summary">
              <div>
                <span>Totale</span>
                <strong>{formatEuro(paymentsInvoice.total)}</strong>
              </div>
              <div>
                <span>Già pagato</span>
                <strong>{formatEuro(paymentsData?.linked_amount ?? paymentsInvoice.linked_amount ?? 0)}</strong>
              </div>
              <div>
                <span>Da pagare</span>
                <strong className="invoice-reconciliation-residual">
                  {formatEuro(paymentsData?.remaining_amount ?? getInvoiceRemainingAmount(paymentsInvoice))}
                </strong>
              </div>
            </div>

            {paymentsLoading ? (
              <p className="invoice-reconciliation-state" role="status">Caricamento pagamenti...</p>
            ) : null}

            {paymentsError ? (
              <p className="invoice-reconciliation-error" role="alert">{paymentsError}</p>
            ) : null}

            {unlinkSuccess ? (
              <p className="upload-feedback success" role="status">{unlinkSuccess}</p>
            ) : null}

            {!paymentsLoading && !paymentsError && paymentsData?.payments?.length === 0 ? (
              <p className="invoice-reconciliation-state">Nessun pagamento registrato.</p>
            ) : null}

            {!paymentToUnlink && paymentsData?.payments?.length > 0 ? (
              <div className="invoice-reconciliation-candidates">
                <h3 className="invoice-payments-section-title">
                  Pagamenti registrati
                </h3>
                {paymentsData.payments.map((payment) => (
                  <article className="invoice-reconciliation-candidate invoice-payment-row" key={payment.link_id}>
                    <div className="invoice-reconciliation-candidate-main">
                      <strong>{payment.counterparty || "Controparte non indicata"}</strong>
                      <p>
                        {payment.date ? new Date(`${payment.date}T00:00:00`).toLocaleDateString("it-IT") : "—"}
                        {" · "}
                        {PAYMENT_METHOD_LABELS[payment.method] || payment.method}
                        {" · "}
                        <span className={`invoice-payment-source ${payment.source}`}>
                          {payment.source === "bank" ? "Bancario" : "Manuale"}
                        </span>
                      </p>
                      <p>Rif.: {payment.reference || "—"}</p>
                    </div>
                    <div className="invoice-reconciliation-candidate-action">
                      <strong>{formatEuro(payment.amount)}</strong>
                      <button
                        type="button"
                        className="invoice-reconciliation-cancel"
                        disabled={unlinkSaving}
                        onClick={() => {
                          setUnlinkError("");
                          setUnlinkSuccess("");
                          setPaymentToUnlink(payment);
                        }}
                      >
                        Rimuovi associazione
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            ) : null}

            {!paymentsLoading && !paymentsError &&
              paymentsData && !paymentToUnlink &&
              Number(paymentsData.remaining_amount ??
                getInvoiceRemainingAmount(paymentsInvoice)) > 0 ? (
                <div className="invoice-add-payment">
                  <button
                    type="button"
                    className="invoice-reconcile-btn"
                    disabled={unlinkSaving}
                    onClick={() => openReconciliation(paymentsInvoice)}
                  >
                    + Associa un pagamento
                  </button>
                  <small>
                    Seleziona un movimento bancario già registrato.
                  </small>
                </div>
            ) : null}

            {paymentToUnlink ? (
              <div className="invoice-reconciliation-confirm invoice-unlink-confirm" role="group" aria-labelledby="invoice-unlink-confirm-title">
                <h3 id="invoice-unlink-confirm-title">Conferma rimozione</h3>

                <div className="invoice-unlink-selected">
                  <small>Pagamento selezionato</small>
                  <strong>{paymentToUnlink.counterparty || "Controparte non indicata"}</strong>
                  <small>
                    {paymentToUnlink.date ? new Date(`${paymentToUnlink.date}T00:00:00`).toLocaleDateString("it-IT") : "—"}
                  </small>
                </div>

                <div className="invoice-unlink-amounts">
                  <div>
                    <span>Importo da scollegare</span>
                    <strong>{formatEuro(paymentToUnlink.amount)}</strong>
                  </div>
                  <div>
                    <span>Nuovo residuo</span>
                    <strong>
                      {formatEuro(
                        (Number(paymentsData?.remaining_amount ?? getInvoiceRemainingAmount(paymentsInvoice)) || 0)
                        + (Number(paymentToUnlink.amount) || 0)
                      )}
                    </strong>
                  </div>
                </div>

                <p className="invoice-unlink-notice">
                  {paymentToUnlink.source === "bank"
                    ? "Il movimento bancario resterà registrato e potrà essere associato nuovamente."
                    : "Il pagamento manuale resterà registrato."}
                </p>
                {unlinkError ? (
                  <p className="invoice-reconciliation-error" role="alert">{unlinkError}</p>
                ) : null}
                <div className="invoice-reconciliation-confirm-actions">
                  <button
                    type="button"
                    className="invoice-reconciliation-cancel"
                    onClick={() => {
                      setPaymentToUnlink(null);
                      setUnlinkError("");
                    }}
                    disabled={unlinkSaving}
                  >
                    Annulla
                  </button>
                  <button
                    type="button"
                    className="invoice-reconcile-btn primary warning"
                    onClick={confirmUnlinkPayment}
                    disabled={unlinkSaving}
                  >
                    {unlinkSaving ? "Scollegamento..." : "Conferma rimozione"}
                  </button>
                </div>
              </div>
            ) : null}
          </section>
        </div>
      ) : null}

      {reconciliationInvoice ? (
        <div
          className="invoice-reconciliation-backdrop"
          role="presentation"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closeReconciliation();
          }}
        >
          <section
            className="invoice-reconciliation-modal invoice-association-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="invoice-reconciliation-title"
          >
            <header className="invoice-reconciliation-head">
              <div>

                <h2 id="invoice-reconciliation-title">Associa pagamento</h2>
                <p>
                  {reconciliationInvoice.supplier || "Fornitore"} · Fattura{" "}
                  {getInvoiceNumberDisplay(reconciliationInvoice.invoice_number)}
                </p>
              </div>
              <button
                type="button"
                className="invoice-reconciliation-close"
                onClick={closeReconciliation}
                disabled={reconciliationSaving}
                aria-label="Chiudi"
              >
                ✕
              </button>
            </header>

            <div className="invoice-reconciliation-summary">

              <div>
                <span>Totale</span>
                <strong>{formatEuro(reconciliationInvoice.total)}</strong>
              </div>
              <div>
                <span>Già pagato</span>
                <strong>
                  {formatEuro(reconciliationData?.linked_amount ?? reconciliationInvoice.linked_amount ?? 0)}
                </strong>
              </div>
              <div>
                <span>Da pagare</span>
                <strong className="invoice-reconciliation-residual">
                  {formatEuro(reconciliationData?.remaining_amount ?? getInvoiceRemainingAmount(reconciliationInvoice))}
                </strong>
              </div>
            </div>

            <button
              type="button"
              className="invoice-reconciliation-cancel invoice-payments-back"
              disabled={reconciliationSaving}
              onClick={() => {
                const invoice = reconciliationInvoice;
                dismissReconciliation();
                openPaymentsManager(invoice);
              }}
            >
              ← Torna ai pagamenti
            </button>

            {!candidateToConfirm ? (
              <h3 className="invoice-payments-section-title">
                Seleziona un movimento bancario
              </h3>
            ) : null}

            {reconciliationLoading ? (
              <p className="invoice-reconciliation-state" role="status">Caricamento movimenti...</p>
            ) : null}

            {reconciliationError ? (
              <p className="invoice-reconciliation-error" role="alert">{reconciliationError}</p>
            ) : null}

            {!reconciliationLoading && reconciliationData?.candidates?.length === 0 ? (
              <p className="invoice-reconciliation-state">Nessun movimento bancario disponibile per questa fattura.</p>
            ) : null}

            {reconciliationData?.candidates?.length > 0 ? (
              <div className="invoice-reconciliation-candidates">
                {reconciliationData.candidates.map((candidate, index) => (
                  <article className="invoice-reconciliation-candidate" key={candidate.id}>
                    <div className="invoice-reconciliation-candidate-main">
                      <div className="invoice-reconciliation-candidate-meta">
                        <time dateTime={candidate.date}>{formatDate(candidate.date)}</time>
                        {candidate.confidence === "reliable" ? (
  <span className="invoice-suggested-badge reliable">
    Affidabile
  </span>
) : candidate.confidence === "possible" ? (
  <span className="invoice-suggested-badge possible">
    Possibile · pagamento parziale
  </span>
) : (
  <span className="invoice-suggested-badge manual-review">
    Da verificare · fornitore non confermato
  </span>
)}
                      </div>
                      <strong>{candidate.counterparty}</strong>
                      <p>{candidate.description}</p>
                    </div>
                    <div className="invoice-reconciliation-candidate-action">
                      <strong>
                        {formatEuro(candidate.payment_amount ?? Math.abs(Number(candidate.amount) || 0))}
                      </strong>
                      <button
                        type="button"
                        className="invoice-reconcile-btn"
                        onClick={() => setCandidateToConfirm(candidate)}
                        disabled={reconciliationSaving}
                      >
                        Associa
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            ) : null}

            {candidateToConfirm ? (
              <div className="invoice-reconciliation-confirm" role="group" aria-labelledby="invoice-reconciliation-confirm-title">
                <h3 id="invoice-reconciliation-confirm-title">Conferma associazione</h3>
                <div className="invoice-confirm-movement">
                  <small>Movimento selezionato</small>
                  <strong>{candidateToConfirm.counterparty}</strong>
                  <small>{formatDate(candidateToConfirm.date)}</small>
                </div>

                <div className="invoice-confirm-amounts">
                  <div>
                    <small>Importo da associare</small>
                    <strong>
                      {formatEuro(candidateToConfirm.payment_amount ?? Math.abs(Number(candidateToConfirm.amount) || 0))}
                    </strong>
                  </div>
                  <div>
                    <small>Residuo dopo il pagamento</small>
                    <strong>
                      {formatEuro(Math.max(0,
                        Math.round(getInvoiceRemainingAmount(reconciliationInvoice) * 100) -
                        Math.round(Number(candidateToConfirm.payment_amount ?? Math.abs(Number(candidateToConfirm.amount) || 0)) * 100)
                      ) / 100)}
                    </strong>
                  </div>
                </div>

                {(candidateToConfirm.confidence === "manual_review" ||
                  String(candidateToConfirm.counterparty || "").trim().toLowerCase() !==
                  String(reconciliationInvoice.supplier || "").trim().toLowerCase()) ? (
                  <p role="alert" className="invoice-confirm-warning">
                    Il fornitore del movimento potrebbe non coincidere con quello della fattura. Verifica prima di confermare.
                  </p>
                ) : null}

                {Number(candidateToConfirm.payment_amount ?? Math.abs(Number(candidateToConfirm.amount) || 0)) <
                  getInvoiceRemainingAmount(reconciliationInvoice) ? (
                  <p className="invoice-confirm-note" role="status">
                    Verrà registrato un pagamento parziale.
                  </p>
                ) : null}

                <div className="invoice-reconciliation-confirm-actions">
                  <button
                    type="button"
                    className="invoice-reconciliation-cancel"
                    onClick={() => setCandidateToConfirm(null)}
                    disabled={reconciliationSaving}
                  >
                    Annulla
                  </button>
                  <button
  type="button"
  className={`invoice-reconcile-btn primary${
    candidateToConfirm.confidence === "manual_review" ? " warning" : ""
  }`}
  onClick={confirmReconciliation}
  disabled={reconciliationSaving}
>
  {reconciliationSaving ? "Associazione..." : "Conferma associazione"}
</button>
                </div>
              </div>
            ) : null}
          </section>
        </div>
      ) : null}

     {selectedInvoice ? (
  <div className="invoice-preview-backdrop">
    <div className="invoice-preview-modal only-document" ref={invoicePreviewRef}>
      <button
        type="button"
        className="invoice-preview-floating-close"
        onClick={closeInvoicePreview}
      >
        ✕
      </button>

      <div className="invoice-preview-body invoice-preview-body-only-document">
        {protectedInvoice.loading ? <p>Caricamento documento...</p> : protectedInvoice.error ? (
          <p role="alert">{protectedInvoice.error}</p>
        ) : selectedInvoiceDocumentUrl ? (
          <div className="invoice-preview-document full">
            {selectedInvoiceIsImage ? (
              <img
                src={selectedInvoiceDocumentUrl}
                alt="Fattura"
              />
            ) : (
              <>
                <div className="invoice-preview-toolbar">
                  <a
                    href={selectedInvoiceDocumentUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="invoice-preview-open-link"
                  >
                    Apri originale
                  </a>
                </div>

                <iframe
                  title="Documento fattura"
                  src={selectedInvoicePreviewUrl}
                />
              </>
            )}
          </div>
        ) : (
          <div className="invoice-preview-empty">
            <h3>Documento non disponibile</h3>
            <p>
                Questa fattura è stata inserita manualmente e non ha un documento allegato.
            </p>
          </div>
        )}
      </div>
    </div>
  </div>
) : null}

      {manualOpen ? (
        <div className="invoice-manual-modal-backdrop">
          <div className="invoice-manual-modal">
            <div className="invoice-manual-modal-head">
              <div>
                <h2>Inserisci fattura manuale</h2>
                <p>Compila tutti i campi per salvare la fattura.</p>
              </div>

              <button
                type="button"
                className="invoice-manual-cancel"
                onClick={closeManualModal}
                disabled={manualSaving}
              >
                ✕
              </button>
            </div>

            <div className="invoice-manual-grid">
              <label className="invoice-manual-field">
                Fornitore
                <input
                  required
                  value={manualForm.supplier}
                  onChange={(event) => updateManualForm("supplier", event.target.value)}
                  placeholder="Es. Fornitore Rossi"
                />
              </label>

              <label className="invoice-manual-field">
                Numero fattura
                <input
                  required
                  value={manualForm.invoice_number}
                  onChange={(event) =>
                    updateManualForm("invoice_number", event.target.value)
                  }
                  placeholder="Es. FT-2026-001"
                />
              </label>

              <label className="invoice-manual-field">
                Data fattura
                <input
                  type="date"
                  required
                  aria-label="Data fattura"
                  value={manualForm.issue_date}
                  onChange={(event) => updateManualForm("issue_date", event.target.value)}
                />
              </label>

              <label className="invoice-manual-field">
                Data scadenza
                <input
                  type="date"
                  required
                  aria-label="Data scadenza"
                  value={manualForm.due_date}
                  onChange={(event) => updateManualForm("due_date", event.target.value)}
                />
              </label>

              <label className="invoice-manual-field">
                Categoria
                <input
                  required
                  value={manualForm.category}
                  onChange={(event) => updateManualForm("category", event.target.value)}
                  placeholder="Es. Bevande"
                />
              </label>

              <label className="invoice-manual-field">
                Totale fattura (IVA inclusa)
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  required
                  value={manualForm.total}
                  onChange={(event) => updateManualForm("total", event.target.value)}
                  placeholder="0,00"
                />
              </label>

              <label className="invoice-manual-field">
                di cui IVA
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  required
                  value={manualForm.vat}
                  onChange={(event) => updateManualForm("vat", event.target.value)}
                  placeholder="0,00"
                />
              </label>
            </div>

            {manualError ? <p className="upload-feedback error">{manualError}</p> : null}

            <div className="invoice-manual-actions">
              <button type="button" onClick={closeManualModal} disabled={manualSaving}>
                Annulla
              </button>

              <button
                type="button"
                className="invoice-manual-submit"
                onClick={submitManualInvoice}
                disabled={manualSaving}
              >
                {manualSaving ? "Salvataggio..." : "Salva fattura"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </main>
  );
}