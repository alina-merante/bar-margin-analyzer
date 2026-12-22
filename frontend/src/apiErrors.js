const IGNORED_LOCATION_PARTS = new Set(["body", "query", "path", "form", "file"]);

const SERVER_ERROR_MESSAGE =
  "Si è verificato un problema sul server. Il file non è stato caricato: riprova tra qualche istante.";
const NETWORK_ERROR_MESSAGE =
  "Impossibile contattare il server. Controlla la connessione e riprova.";
const UNEXPECTED_ERROR_MESSAGE =
  "Si è verificato un errore imprevisto durante il caricamento. Riprova.";

function formatValidationItem(item) {
  if (typeof item === "string") return item.trim();
  if (!item || typeof item !== "object") return "";

  const message = typeof item.msg === "string" ? item.msg.trim() : "";
  if (!message) return "";

  const location = Array.isArray(item.loc)
    ? item.loc.filter((part) => !IGNORED_LOCATION_PARTS.has(part)).join(".")
    : "";

  return location ? `${location}: ${message}` : message;
}

function formatDetail(detail) {
  if (typeof detail === "string") return detail.trim();

  if (Array.isArray(detail)) {
    return detail.map(formatValidationItem).filter(Boolean).join("\n");
  }

  if (detail && typeof detail === "object") {
    for (const key of ["message", "msg", "detail"]) {
      const value = formatDetail(detail[key]);
      if (value) return value;
    }
  }

  return "";
}

// Accepts a raw response body (text) or an already parsed payload and returns
// the human readable backend detail, or "" when none is available.
export function extractApiErrorMessage(body) {
  if (body === null || body === undefined) return "";

  let payload = body;

  if (typeof body === "string") {
    const text = body.trim();
    if (!text) return "";

    try {
      payload = JSON.parse(text);
    } catch {
      return text.startsWith("<") ? "" : text;
    }
  }

  if (payload && typeof payload === "object" && !Array.isArray(payload)) {
    return formatDetail(payload.detail ?? payload.message);
  }

  return formatDetail(payload);
}

function formatBankValidationError(message) {
  const correction =
    " Correggi il documento prima di caricarlo nuovamente.";

  const notImported =
    " Nessun movimento bancario è stato importato.";

  const rowError = message.match(
    /^Invalid row at line \d+:\s*(.*)$/i
  );

  const reason = rowError ? rowError[1] : message;

  if (rowError && /^amount is required/i.test(reason)) {
    return "Nel documento mancano uno o più importi." +
      correction + notImported;
  }

  if (
    rowError &&
    /^(amount\b|.*decimal\.ConversionSyntax)/i.test(reason)
  ) {
    return "Nel documento è presente un importo non valido." +
      correction + notImported;
  }

  if (
    rowError &&
    /^(date\b|Invalid isoformat string|day is out of range|month must be)/i.test(reason)
  ) {
    return "Nel documento è presente una data non valida." +
      correction + notImported;
  }

  if (
    (rowError && /^description\b/i.test(reason)) ||
    /^description is required at line \d+/i.test(message)
  ) {
    return "Nel documento sono presenti movimenti con una descrizione mancante o non valida." +
      correction + notImported;
  }

  if (rowError) {
    return "Nel documento sono presenti dati non validi. Controlla le date, le descrizioni e gli importi." +
      correction + notImported;
  }

  if (/required headers|header .*duplicated/i.test(message)) {
    return "Il documento deve contenere correttamente le colonne relative a data, descrizione e importo." +
      correction + notImported;
  }

  if (/single sheet with data/i.test(message)) {
    return "Il documento Excel contiene più fogli con dati. Carica un documento con un solo foglio di movimenti bancari." +
      notImported;
  }

  if (/file is empty|does not contain any data/i.test(message)) {
    return "Il documento non contiene movimenti bancari. Controlla il file e riprova." +
      notImported;
  }

  if (/too large|more than .* rows|exceeds .* rows/i.test(message)) {
    return "Il documento supera le dimensioni consentite. Prova a suddividerlo in più file." +
      notImported;
  }

  if (/unsupported Excel format|Please upload a CSV or Excel file/i.test(message)) {
    return "Il formato del documento non è supportato. Carica un file CSV o Excel." +
      notImported;
  }

  if (/UTF-8 encoded|unsupported structure|Excel file/i.test(message)) {
    return "Non è stato possibile leggere il documento. Controlla il file o scaricalo nuovamente dalla tua banca." +
      notImported;
  }

  return "";
}

export function formatBankImportMessage(imported, skipped) {
  if (imported === 0 && skipped > 0) {
    return "Tutti i movimenti bancari contenuti nel documento sono già stati registrati. Nessun nuovo movimento è stato importato.";
  }

  if (imported === 0) {
    return "Il caricamento non ha prodotto nuovi movimenti bancari.";
  }

  const importedMessage = imported === 1
    ? "È stato importato correttamente 1 nuovo movimento bancario."
    : `Sono stati importati correttamente ${imported} nuovi movimenti bancari.`;

  const skippedMessage = skipped === 1
    ? " Un altro movimento era già presente e non è stato registrato nuovamente."
    : ` Altri ${skipped} movimenti erano già presenti e non sono stati registrati nuovamente.`;

  return importedMessage + (skipped > 0 ? skippedMessage : "");
}

export function buildUploadError({ status, detail, context } = {}) {
  let message = typeof detail === "string" ? detail.trim() : "";

  if (context === "bank" && [400, 413, 422].includes(status)) {
    const friendlyMessage = formatBankValidationError(message);

    if (friendlyMessage) {
      return {
        variant: "error",
        title: "Caricamento non riuscito",
        message: friendlyMessage,
      };
    }

    return {
      variant: "error",
      title: "Caricamento non riuscito",
      message: "Non è stato possibile importare il documento. Controlla il file e riprova.",
    };
  }

  if (status === 409) {
    return {
      variant: "error",
      title: "Documento già presente",
      message: message || "Questo documento risulta già caricato.",
    };
  }

  if (status === 422) {
    return {
      variant: "error",
      title: "Dati non validi",
      message:
        message ||
        "Il file caricato non è valido o non è leggibile. Controlla il documento e riprova.",
    };
  }

  if (status >= 500) {
    return {
      variant: "error",
      title: "Errore del server",
      message: SERVER_ERROR_MESSAGE,
    };
  }

  return {
    variant: "error",
    title: "Caricamento non riuscito",
    message:
      message ||
      (status
        ? `Il server ha rifiutato il file (errore ${status}).`
        : UNEXPECTED_ERROR_MESSAGE),
  };
}

export class UploadApiError extends Error {
  constructor(uploadError) {
    super(uploadError.message);
    this.name = "UploadApiError";
    this.uploadError = uploadError;
  }
}

export async function uploadErrorFromResponse(response, context) {
  let bodyText = "";

  try {
    bodyText = await response.text();
  } catch {
    bodyText = "";
  }

  return buildUploadError({
    status: response.status,
    detail: extractApiErrorMessage(bodyText),
    context,
  });
}

export function toUploadError(error) {
  if (error instanceof UploadApiError) return error.uploadError;

  if (error instanceof TypeError) {
    return {
      variant: "error",
      title: "Connessione non riuscita",
      message: NETWORK_ERROR_MESSAGE,
    };
  }

  return {
    variant: "error",
    title: "Caricamento non riuscito",
    message: UNEXPECTED_ERROR_MESSAGE,
  };
}
