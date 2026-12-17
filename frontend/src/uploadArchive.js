export const UPLOAD_CATEGORIES = [
  {
    id: "invoices",
    label: "Fatture fornitori",
    permission: "invoices.upload",
  },
  {
    id: "bank",
    label: "Movimenti bancari",
    permission: "documents.upload",
  },
  {
    id: "cash-ledger",
    label: "Pagamenti in contanti",
    permission: "cash_closures.upload",
  },
  {
    id: "other",
    label: "Altro documento",
    permission: "documents.upload",
  },
];

export const UPLOAD_FILE_EXTENSIONS = {
  "daily-cash": ["csv", "xlsx", "xls", "txt", "pdf", "jpg", "jpeg", "png", "webp"],
  invoices: ["pdf", "jpg", "jpeg", "png", "xml", "webp", "heic", "heif"],
  bank: ["csv", "xlsx", "xls", "pdf"],
  "cash-ledger": ["csv", "xlsx", "xls", "pdf"],
  other: ["pdf", "jpg", "jpeg", "png", "csv", "xlsx", "xls", "xml", "txt", "webp"],
};

export function getAvailableUploadCategories(permissions = [], isOwner = false) {
  const grantedPermissions = new Set(permissions);
  return UPLOAD_CATEGORIES.filter(
    ({ permission }) => isOwner || grantedPermissions.has(permission)
  );
}

export function getUploadFileAccept(category) {
  return (UPLOAD_FILE_EXTENSIONS[category] || [])
    .map((extension) => `.${extension}`)
    .join(",");
}

export function getUploadFileFormatError(file, category) {
  const fileName = String(file?.name || "");
  const extension = fileName.includes(".")
    ? fileName.split(".").pop().toLowerCase()
    : "";
  const supportedExtensions = UPLOAD_FILE_EXTENSIONS[category] || [];

  if (!supportedExtensions.includes(extension)) {
    return "Formato file non supportato per questa categoria. Seleziona un altro documento.";
  }

  return "";
}

export function getDocumentArchiveStatus(documentStatus, closureStatus) {
  if (closureStatus === "approved") return "Approvata";
  if (closureStatus === "annulled") return "Annullata";
  if (closureStatus === "pending") return "Da verificare";
  if (closureStatus === "rejected") return "Rifiutata";

  const knownStatuses = {
    processed: "Elaborato",
    pending: "In attesa",
    processing: "In elaborazione",
    uploaded: "Caricato",
    approved: "Approvato",
    rejected: "Rifiutato",
    failed: "Elaborazione non riuscita",
    error: "Errore",
    annulled: "Annullato",
    Elaborato: "Elaborato",
    "Da verificare": "Da verificare",
    Rifiutata: "Rifiutata",
  };

  return knownStatuses[documentStatus] || "Stato non disponibile";
}

export function isCashClosureDocument(document, closureStatus = "") {
  const section = String(document?.section || "").trim().toLocaleLowerCase("it-IT");
  return (
    ["cash", "cash_closure", "chiusure di cassa"].includes(section) ||
    ["pending", "approved", "rejected", "annulled"].includes(closureStatus) ||
    ["Da verificare", "Rifiutata"].includes(document?.status)
  );
}

export function normalizeUploadSearch(value = "") {
  return String(value)
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

export function filterUploadHistory(entries, { query = "", category = "all", status = "all" } = {}) {
  const normalizedQuery = normalizeUploadSearch(query);

  return entries.filter((entry) => {
    if (category !== "all" && entry.tab !== category) return false;
    if (status !== "all" && entry.statusLabel !== status) return false;
    if (!normalizedQuery) return true;

    const searchableText = [
      entry.title,
      entry.detailLabel,
      entry.subtitle,
      entry.raw?.supplier,
      entry.raw?.invoice_number,
    ]
      .filter(Boolean)
      .join(" ");

    return normalizeUploadSearch(searchableText).includes(normalizedQuery);
  });
}

export function paginateUploadHistory(entries, requestedPage, pageSize = 10) {
  const safePageSize = Math.max(1, Math.floor(Number(pageSize) || 10));
  const pageCount = Math.max(1, Math.ceil(entries.length / safePageSize));
  const currentPage = Math.min(
    pageCount,
    Math.max(1, Math.floor(Number(requestedPage) || 1))
  );
  const startIndex = (currentPage - 1) * safePageSize;

  return {
    currentPage,
    pageCount,
    startIndex,
    entries: entries.slice(startIndex, startIndex + safePageSize),
  };
}

export function formatUploadHistoryCount(count) {
  return `${count} ${count === 1 ? "documento" : "documenti"}`;
}

export function getUploadStatusTone(status) {
  if (["Elaborato", "Approvato", "Approvata", "Pagata"].includes(status)) return "success";
  if (["In attesa", "In elaborazione", "Caricato", "Da pagare", "Da verificare", "Da correggere"].includes(status)) {
    return "waiting";
  }
  if (["Elaborazione non riuscita", "Errore", "Rifiutata", "Rifiutato"].includes(status)) return "error";
  return "neutral";
}