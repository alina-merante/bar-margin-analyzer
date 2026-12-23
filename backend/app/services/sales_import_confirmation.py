from bisect import bisect_left, bisect_right
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal

from sqlalchemy import and_, or_, select

from app.models import Product, SaleLine
from app.models.bank_import_draft import utc_now
from app.models.sales_import import SalesImport, SalesImportLine
from app.models.sales_import_draft import SalesImportOverlapDecision


REPLACE_IMPORT = "replace_conflicting_import"
EXCLUDE_ROWS = "exclude_overlapping_rows"
OCR_STATUSES = {"partial", "ocr_required"}
SOURCE_FILENAME_MAX_LENGTH = 255


class SalesConfirmationError(Exception):
    def __init__(self, status_code, code, message, **details):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def scope_of(item):
    """Intervallo di date di una riga di bozza o di una riga confermata."""
    if item.granularity == "day":
        return item.sale_date, item.sale_date

    return item.period_start, item.period_end


def product_key(item):
    """Prodotto di una riga: id se presente, altrimenti nome normalizzato."""
    if item.product_id is not None:
        return ("id", item.product_id)

    return ("name", (item.product_name or "").strip().casefold())


def overlaps(first, second):
    return first[0] <= second[1] and second[0] <= first[1]


def covers(outer, inner):
    return outer[0] <= inner[0] and inner[1] <= outer[1]


def has_valid_scope(row):
    if row.granularity == "day":
        return (
            row.sale_date is not None
            and row.period_start is None
            and row.period_end is None
        )

    if row.granularity == "period":
        return (
            row.sale_date is None
            and row.period_start is not None
            and row.period_end is not None
            and row.period_start <= row.period_end
        )

    return False


def is_valid_row(row):
    if not has_valid_scope(row):
        return False

    if not (row.product_name or "").strip():
        return False

    if row.quantity is None or not row.quantity.is_finite() or row.quantity < 0:
        return False

    # Il totale resta NULL se assente: un valore presente deve essere valido.
    if row.total is not None and (
        not row.total.is_finite()
        or row.total != row.total.quantize(Decimal("0.01"))
    ):
        return False

    return True


def check_blocking_state(draft):
    if draft.extraction_status in OCR_STATUSES:
        raise SalesConfirmationError(
            409,
            "ocr_pages_missing",
            "Il documento contiene pagine OCR mancanti o non elaborate.",
            ocr_pages=list(draft.extraction_metadata.get("ocr_pages") or []),
        )

    unresolved = sorted({
        row.position
        for row in draft.rows
        if not row.is_deleted
        for flag in row.flags or []
        if flag.get("severity") == "review" and not flag.get("resolved")
    })

    if unresolved:
        raise SalesConfirmationError(
            409,
            "unresolved_anomalies",
            "Risolvi le anomalie di estrazione prima di confermare.",
            rows=unresolved,
        )


def check_active_rows(db, bar_id, rows):
    invalid = [row.position for row in rows if not is_valid_row(row)]

    if invalid:
        raise SalesConfirmationError(
            409,
            "invalid_rows",
            "Alcune righe non sono valide: correggile o escludile.",
            rows=invalid,
        )

    for row in rows:
        if row.product_id is None:
            continue

        product = db.get(Product, row.product_id)

        if product is None or product.bar_id != bar_id:
            raise SalesConfirmationError(
                422,
                "product_not_in_bar",
                "Il prodotto selezionato non appartiene a questo bar.",
                rows=[row.position],
            )


def legacy_conflicting_dates(db, bar_id, dates):
    """Date legacy sovrapposte alle importazioni PLU attive."""
    dates = sorted(set(dates))
    if not dates:
        return []

    low, high = dates[0], dates[-1]

    scopes = db.execute(
        select(
            SalesImportLine.sale_date,
            SalesImportLine.period_start,
            SalesImportLine.period_end,
        )
        .join(SalesImport, and_(
            SalesImport.id == SalesImportLine.import_id,
            SalesImport.bar_id == SalesImportLine.bar_id,
        ))
        .where(
            SalesImport.bar_id == bar_id,
            SalesImportLine.bar_id == bar_id,
            SalesImport.status == "active",
            or_(
                SalesImportLine.sale_date.between(low, high),
                and_(
                    SalesImportLine.period_start <= high,
                    SalesImportLine.period_end >= low,
                ),
            ),
        )
        .distinct()
    ).all()

    conflicts = set()
    for day, start, end in scopes:
        start, end = (day, day) if day is not None else (start, end)
        conflicts.update(dates[
            bisect_left(dates, start):bisect_right(dates, end)
        ])

    return sorted(conflicts)


def check_legacy_conflicts(db, bar_id, active_rows):
    """Vendite legacy del bar attivo non sostituibili: bloccano la conferma.

    Le chiusure di cassa non rientrano nel controllo: coesistono con i report PLU.
    """
    scopes = [scope_of(row) for row in active_rows]
    low = min(start for start, _ in scopes)
    high = max(end for _, end in scopes)

    existing_dates = set(db.scalars(
        select(SaleLine.date).where(
            SaleLine.bar_id == bar_id,
            SaleLine.date.between(low, high),
        )
    ).all())

    conflicting = [
        row.position
        for row, scope in zip(active_rows, scopes)
        if any(scope[0] <= day <= scope[1] for day in existing_dates)
    ]

    if conflicting:
        raise SalesConfirmationError(
            409,
            "legacy_sales_conflict",
            "Le righe si sovrappongono a vendite già registrate: escludile.",
            rows=conflicting,
        )


def find_import_conflicts(db, bar_id, all_scopes, active_scopes):
    """Import confermati di questo bar che si sovrappongono alla bozza.

    Restituisce, per ogni import in conflitto, tutte le sue righe (anche
    quelle fuori dall'intervallo, perché una sostituzione le voiderebbe) e
    se la sovrapposizione riguarda almeno una riga attiva.
    """
    low = min(start for start, _ in all_scopes)
    high = max(end for _, end in all_scopes)

    candidate_ids = db.scalars(
        select(SalesImportLine.import_id)
        .join(SalesImport, SalesImport.id == SalesImportLine.import_id)
        .where(
            SalesImportLine.bar_id == bar_id,
            SalesImport.status == "active",
            or_(
                and_(
                    SalesImportLine.granularity == "day",
                    SalesImportLine.sale_date.between(low, high),
                ),
                and_(
                    SalesImportLine.granularity == "period",
                    SalesImportLine.period_start <= high,
                    SalesImportLine.period_end >= low,
                ),
            ),
        )
        .distinct()
    ).all()

    if not candidate_ids:
        return {}

    lines = db.scalars(
        select(SalesImportLine).where(
            SalesImportLine.bar_id == bar_id,
            SalesImportLine.import_id.in_(candidate_ids),
        )
    ).all()

    grouped = defaultdict(list)

    for line in lines:
        grouped[line.import_id].append(line)

    conflicts = {}

    for import_id, import_lines in grouped.items():
        touched = [
            line for line in import_lines
            if any(overlaps(scope_of(line), scope) for scope in all_scopes)
        ]

        if not touched:
            continue

        active_hit = any(
            overlaps(scope_of(line), scope)
            for line in touched
            for scope in active_scopes
        )
        conflicts[import_id] = (import_lines, active_hit)

    return conflicts


def resolve_import_decisions(conflicts, active_rows, decisions):
    requested = {}

    for decision in decisions:
        if decision.import_id in requested:
            raise SalesConfirmationError(
                422,
                "decision_duplicated",
                "Ogni importazione in conflitto può avere una sola decisione.",
            )

        requested[decision.import_id] = decision.decision

    not_applicable = sorted(set(requested) - set(conflicts))

    if not_applicable:
        raise SalesConfirmationError(
            422,
            "decision_not_applicable",
            "Alcune decisioni non corrispondono a sovrapposizioni attive.",
            imports=not_applicable,
        )

    missing = sorted(set(conflicts) - set(requested))

    if missing:
        raise SalesConfirmationError(
            409,
            "overlap_decision_required",
            "Scegli come risolvere ogni sovrapposizione con importazioni precedenti.",
            imports=missing,
        )

    for import_id, (lines, active_hit) in conflicts.items():
        if requested[import_id] == REPLACE_IMPORT:
            if not active_hit:
                raise SalesConfirmationError(
                    422,
                    "decision_not_applicable",
                    "Non ci sono righe attive da sostituire con questa importazione.",
                    imports=[import_id],
                )

            # Sostituzione consentita solo se ogni riga precedente (prodotto e
            # periodo) è coperta da una riga attiva dello stesso prodotto:
            # nessuna vendita non sovrapposta viene persa.
            if not all(
                any(
                    product_key(row) == product_key(line)
                    and covers(scope_of(row), scope_of(line))
                    for row in active_rows
                )
                for line in lines
            ):
                raise SalesConfirmationError(
                    409,
                    "replacement_not_compatible",
                    "L'importazione precedente contiene vendite non coperte: "
                    "escludi le righe sovrapposte invece di sostituirla.",
                    imports=[import_id],
                )

        elif active_hit:
            raise SalesConfirmationError(
                409,
                "overlap_with_active_rows",
                "Le righe attive si sovrappongono a un'importazione precedente: "
                "escludile oppure sostituisci l'importazione.",
                imports=[import_id],
            )

    return requested


def confirm_sales_import(db, draft, context, decisions):
    """Conferma la bozza PLU in una sola transazione (commit a carico del chiamante).

    La chiamata deve avvenire con bozza e bar già bloccati. Ogni errore di
    validazione viene sollevato prima di modificare lo stato.
    """
    bar_id = context.bar.id

    if draft.status != "pending":
        raise SalesConfirmationError(
            409, "draft_not_pending", "La bozza non è più in attesa di revisione."
        )

    if draft.document.bar_id != bar_id:
        raise SalesConfirmationError(
            404, "draft_not_found", "Bozza di importazione non trovata."
        )

    check_blocking_state(draft)

    active_rows = sorted(
        (row for row in draft.rows if not row.is_deleted),
        key=lambda row: row.position,
    )

    if not active_rows:
        raise SalesConfirmationError(
            422, "no_rows", "Non ci sono righe valide da confermare."
        )

    check_active_rows(db, bar_id, active_rows)

    source_taken = db.scalar(
        select(SalesImport.id).where(
            SalesImport.bar_id == bar_id,
            SalesImport.source_sha256 == draft.source_sha256,
            SalesImport.status == "active",
        ).limit(1)
    )

    if source_taken is not None:
        raise SalesConfirmationError(
            409,
            "source_already_imported",
            "Questo report è già stato confermato.",
        )

    active_scopes = [scope_of(row) for row in active_rows]
    all_scopes = active_scopes + [
        scope_of(row) for row in draft.rows
        if row.is_deleted and has_valid_scope(row)
    ]

    check_legacy_conflicts(db, bar_id, active_rows)

    conflicts = find_import_conflicts(db, bar_id, all_scopes, active_scopes)
    requested = resolve_import_decisions(conflicts, active_rows, decisions)

    now = utc_now()
    replaced = []

    for import_id, decision in sorted(requested.items()):
        if decision == REPLACE_IMPORT:
            previous = db.get(SalesImport, import_id)
            previous.status = "voided"
            previous.voided_at = now
            previous.voided_by_user_id = context.user.id
            previous.void_reason = f"Sostituito dalla bozza PLU {draft.id}."
            replaced.append(import_id)

        db.add(SalesImportOverlapDecision(
            bar_id=bar_id,
            draft_id=draft.id,
            conflicting_import_id=import_id,
            draft_version=draft.version,
            decision=decision,
            decided_by_user_id=context.user.id,
            decided_at=now,
        ))

    db.flush()

    sales_import = SalesImport(
        bar_id=bar_id,
        draft_id=draft.id,
        document_id=draft.document_id,
        source_sha256=draft.source_sha256,
        source_filename=(draft.document.original_filename or "")[:SOURCE_FILENAME_MAX_LENGTH],
        register_key=draft.register_key,
        status="active",
        confirmed_at=now,
        confirmed_by_user_id=context.user.id,
    )
    db.add(sales_import)
    db.flush()

    for row in active_rows:
        db.add(SalesImportLine(
            bar_id=bar_id,
            import_id=sales_import.id,
            position=row.position,
            draft_row_id=row.id,
            granularity=row.granularity,
            sale_date=row.sale_date,
            period_start=row.period_start,
            period_end=row.period_end,
            plu_code=row.plu_code or None,
            product_name=row.product_name.strip(),
            product_id=row.product_id,
            quantity=row.quantity,
            total=row.total,
            source_page=row.source_page,
            source_row=row.source_row,
            original_values=deepcopy(row.original_values or {}),
            created_at=now,
        ))

    excluded_rows = sum(1 for row in draft.rows if row.is_deleted)

    draft.status = "confirmed"
    draft.confirmed_at = now
    draft.confirmed_by_user_id = context.user.id
    draft.confirmation_result = {
        "sales_import_id": sales_import.id,
        "imported_rows": len(active_rows),
        "excluded_rows": excluded_rows,
        "replaced_import_ids": replaced,
        "overlap_decisions": [
            {"conflicting_import_id": import_id, "decision": decision}
            for import_id, decision in sorted(requested.items())
        ],
    }
    draft.version += 1
    draft.updated_at = now

    draft.document.status = "Elaborato"
    draft.document.result = "Report vendite importato"

    db.flush()

    return sales_import
