export function activeBankRows(draft) {
  return (draft?.rows ?? []).filter(row => !row.is_deleted);
}

export function isIncompleteBankRow(row) {
  return !row.booking_date ||
    !row.description?.trim() ||
    row.amount === null ||
    row.amount === undefined ||
    row.amount === "";
}

export function bankRowNeedsSign(row) {
  return (row.flags ?? []).some(flag =>
    flag.code === "segno_non_verificabile" && !flag.resolved
  );
}

export function bankRowNeedsReview(row, draft) {
  return isIncompleteBankRow(row) ||
    (row.flags ?? []).some(flag => flag.severity === "review" && !flag.resolved) ||
    (draft?.review_balance_check?.running_balance_row_ids ?? [])
      .includes(row.id);
}

export function bankRowIsDuplicate(row, draft) {
  return Number(draft?.duplicate_candidates?.[row.id] ?? 0) > 0;
}

export function bankReviewCounts(draft) {
  const rows = activeBankRows(draft);

  return {
    all: rows.length,
    review: rows.filter(row => bankRowNeedsReview(row, draft)).length,
    duplicates: rows.filter(row => bankRowIsDuplicate(row, draft)).length,
    incomplete: rows.filter(isIncompleteBankRow).length,
  };
}

export function filterBankRows(draft, filter = "all", search = "") {
  const query = search.trim().toLocaleLowerCase("it-IT");

  return activeBankRows(draft).filter(row => {
    if (filter === "review" && !bankRowNeedsReview(row, draft)) {
      return false;
    }

    if (filter === "duplicates" && !bankRowIsDuplicate(row, draft)) {
      return false;
    }

    const searchable = [
      row.booking_date,
      row.value_date,
      row.description,
      row.amount,
      formatBankMoney(row.amount),
    ].filter(value => value != null).join(" ").toLocaleLowerCase("it-IT");

    return !query || searchable.includes(query);
  });
}

export function paginateBankRows(rows, page = 1, pageSize = 25) {
  const totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
  const currentPage = Math.max(1, Math.min(page, totalPages));

  return {
    rows: rows.slice(
      (currentPage - 1) * pageSize,
      currentPage * pageSize
    ),
    page: currentPage,
    totalPages,
    totalRows: rows.length,
  };
}

export function formatBankMoney(value) {
  if (value === null || value === undefined || value === "") {
    return "Non disponibile";
  }

  const number = Number(value);

  if (!Number.isFinite(number)) return "Non disponibile";

  return new Intl.NumberFormat("it-IT", {
    style: "currency",
    currency: "EUR",
    useGrouping: "always",
  }).format(number);
}

export function bankBalanceAnomalies(draft) {
  const check = draft?.review_balance_check ?? {};

  const anomalies = [
    "status",
    "totals_status",
    "running_balance_status",
  ].filter(key => check[key] === "mismatch");

  if (check.unresolved_original_running_balance) {
    anomalies.push("unresolved_original_running_balance");
  }

  return anomalies;
}

export function bankConfirmationBlockers(draft) {
  const blockers = [];
  const rows = activeBankRows(draft);

  if (draft?.status !== "pending") {
    blockers.push("Il documento non è in attesa di verifica.");
  }

  if (!rows.length) {
    blockers.push("Nessun movimento da importare.");
  }

  if (rows.some(bankRowNeedsSign)) {
    blockers.push("Indica Entrata o Uscita per gli importi segnalati.");
  }

  if (rows.some(isIncompleteBankRow)) {
    blockers.push("Completa tutti i campi obbligatori.");
  }

  if (
    draft?.review_balance_check?.requires_ocr ||
    draft?.extraction_metadata?.requires_ocr
  ) {
    blockers.push("Il documento richiede una lettura OCR.");
  }

  if (!draft?.review_balance_check?.calculation_complete) {
    blockers.push("I controlli sui movimenti non sono completi.");
  }

  if (
    !draft?.duplicate_candidates ||
    typeof draft.duplicate_candidates !== "object"
  ) {
    blockers.push("Aggiorna il controllo dei duplicati.");
  }

  return blockers;
}

export function buildBankConfirmation(draft, {
  acknowledged = false,
  overrideAcknowledged = false,
  overrideReason = "",
  forcedRowIds = [],
} = {}) {
  const blockers = bankConfirmationBlockers(draft);

  if (blockers.length) {
    throw new Error(blockers.join(" "));
  }

  if (!acknowledged) {
    throw new Error("Conferma di aver verificato i movimenti.");
  }

  const anomalies = bankBalanceAnomalies(draft);
  const reason = overrideReason.trim();

  if (anomalies.length && (!overrideAcknowledged || !reason)) {
    throw new Error("Autorizza e motiva le anomalie di quadratura.");
  }

  if (anomalies.length && reason.length > 1000) {
    throw new Error("La motivazione non può superare 1000 caratteri.");
  }

  const candidates = draft.duplicate_candidates;
  const activeIds = new Set(activeBankRows(draft).map(row => row.id));
  const forced = [...new Set(forcedRowIds)];

  if (forced.some(id => !activeIds.has(id) || !(candidates[id] > 0))) {
    throw new Error("Aggiorna la selezione dei duplicati.");
  }

  return {
    version: draft.version,
    review_acknowledged: true,
    balance_override_acknowledged: anomalies.length > 0,
    balance_override_reason: anomalies.length ? reason : null,
    force_import_row_ids: forced,
    duplicate_candidates_seen: { ...candidates },
  };
}
