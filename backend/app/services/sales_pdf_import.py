"""Parser delle vendite per prodotto (PLU) da PDF nativi.

Riusa l'estrazione del testo PDF del modulo bancario e le regole di
interpretazione dei valori di sales_import. Le colonne sono riconosciute da
intestazioni italiane o inglesi, indipendentemente dal registratore di cassa.
I valori originali e la pagina di provenienza sono conservati; le anomalie sono
segnalate e le righe non vengono né corrette né scartate né deduplicate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from app.services import bank_excel, bank_pdf_text
from app.services.bank_statement_common import BankStatementError, StatementLimits, Word
from app.services.bank_statement_parser import Row, _cluster_rows
from app.services.sales_import import (
    DATE_ORDERS,
    FIELD_LABELS,
    FIELDS,
    HEADER_ALIASES,
    SalesImportError,
    SalesRow,
    _build_row,
    _Line,
    _normalize_header,
    _parse_date_text,
)

STATUS_PARSED = "parsed"
STATUS_PARTIAL = "partial"
STATUS_OCR_REQUIRED = "ocr_required"

PDF_REQUIRED_FIELDS = ("product", "quantity")
HEADER_GAP_RATIO = 1.0

_FIELD = "field"
_PRICE = "price"
_AMBIGUOUS = "ambiguous"
_BARE = "bare"
_STAFF = "staff"
_UNKNOWN = "unknown"

# Prezzo unitario: non è mai un ricavo.
UNIT_PRICE_LABELS = frozenset(
    _normalize_header(label)
    for label in ("prezzo unitario", "prezzo unit", "p unit", "unit price", "prezzo cad", "prezzo singolo")
)
# Etichette generiche: sono unitarie solo se il report ha anche una colonna totale.
BARE_PRICE_LABELS = frozenset(_normalize_header(label) for label in ("prezzo", "price", "valore", "value"))
# Totali di riga riconosciuti solo per il PDF, oltre agli alias di sales_import.
REVENUE_LABELS = frozenset(
    _normalize_header(label)
    for label in (
        "prezzo totale", "total price", "valore delle vendite", "valore vendite", "valore venduto",
        "totale vendite", "sales value", "sales amount", "net sales", "gross sales",
    )
)
STAFF_LABELS = frozenset(
    _normalize_header(label)
    for label in (
        "cameriere", "cameriera", "operatore", "operatrice", "addetto", "staff",
        "waiter", "server", "cassiere", "employee", "dipendente",
    )
)

PREAMBLE_REASON = "prima dell'intestazione"
FOOTER_REASON = "piè di pagina"
SUMMARY_REASON = "riga di riepilogo"
REPEATED_HEADER_REASON = "intestazione ripetuta"
NO_TOTAL_NOTE = "colonna totale non presente: il totale vendite non è disponibile"
AMBIGUOUS_HEADER_NOTE = "intestazione ambigua (prezzo o valore): il valore non è attribuito a unitario né a totale"
AMBIGUOUS_VALUE_ISSUE = "valore in colonna ambigua: verificare se è prezzo unitario o totale"
NO_NUMBERS_ISSUE = "riga non interpretabile: nessun valore numerico"
NAME_CONTINUATION_ISSUE = "nome prodotto su più righe: verificare"
INCOMPLETE_NOTE = "importazione incompleta: alcune pagine non hanno testo utilizzabile e richiedono OCR"

_HAS_DIGIT = re.compile(r"\d")
_NUMERIC_TAIL = r"(?: [\d ,€-]*)?"
_SUMMARY = re.compile(
    r"(?:totale generale|totale|totali|subtotale|sub totale|riepilogo|total|grand total|subtotal|totals|summary)"
    + _NUMERIC_TAIL
)
_FOOTER = re.compile(r"(?:pagina|page) \d+(?: (?:di|of) \d+)?")
_PERIOD_IT = re.compile(r"\bdal\s+(\S+)\s+al\s+(\S+)", re.IGNORECASE)
_PERIOD_EN = re.compile(r"\bfrom\s+(\S+)\s+to\s+(\S+)", re.IGNORECASE)
_PERIOD_RANGE = re.compile(r"\b(?:periodo|period)\s*:?\s*(\S+)\s*[-–]\s*(\S+)", re.IGNORECASE)
_PERIOD_LABEL = re.compile(r"\b(?:periodo|period)\b", re.IGNORECASE)


@dataclass(frozen=True)
class ReportLine:
    source_page: int
    source_row: int
    text: str
    reason: str


@dataclass(frozen=True)
class SalesPdfResult:
    status: str
    page_count: int
    rows: tuple[SalesRow, ...] = ()
    header: tuple[str, ...] = ()
    skipped: tuple[ReportLine, ...] = ()
    notes: tuple[str, ...] = ()
    ocr_pages: tuple[int, ...] = ()
    period_text: str | None = None

    @property
    def requires_ocr(self) -> bool:
        return bool(self.ocr_pages)

    @property
    def review_rows(self) -> tuple[SalesRow, ...]:
        return tuple(row for row in self.rows if row.needs_review)


@dataclass(frozen=True)
class _Column:
    label: str
    kind: str
    field: str | None
    x0: float
    x1: float


def parse_sales_pdf(
    content: bytes,
    *,
    date_order: str | None = None,
    limits: StatementLimits | None = None,
    work_dir: str | None = None,
) -> SalesPdfResult:
    if date_order is not None and date_order not in DATE_ORDERS:
        raise SalesImportError("Ordine date non valido: usare dmy o mdy", 422)
    active = limits if limits is not None else StatementLimits()
    try:
        extraction = bank_pdf_text.extract_pdf_pages(content, active, work_dir=work_dir)
    except BankStatementError as exc:
        raise SalesImportError(str(exc), exc.status_code) from exc
    notes: list[str] = []
    skipped: list[ReportLine] = []
    rows: list[SalesRow] = []
    preamble: list[str] = []
    layout: tuple[_Column, ...] | None = None
    period: tuple | None = None
    period_text: str | None = None

    for page in extraction.pages:
        if page.needs_ocr:
            continue
        lines = _cluster_rows(page)
        # Una riga di nome può continuare solo la riga dati immediatamente precedente della stessa pagina.
        previous_open = False
        index = 0
        while index < len(lines):
            line = lines[index]
            source_row = index + 1
            detected, consumed = _detect_header(lines, index)
            if detected is not None:
                header_text = " ".join(item.text for item in lines[index:index + consumed])
                if layout is None:
                    period_text, period = _find_period(preamble, date_order, notes)
                else:
                    skipped.append(ReportLine(page.number, source_row, header_text, REPEATED_HEADER_REASON))
                if all(column.field != "total" for column in detected):
                    notes.append(NO_TOTAL_NOTE)
                if any(column.kind == _AMBIGUOUS for column in detected):
                    notes.append(AMBIGUOUS_HEADER_NOTE)
                layout = detected
                previous_open = False
                index += consumed
                continue

            index += 1
            key = _key(line.text)
            if layout is None:
                preamble.append(line.text)
                skipped.append(ReportLine(page.number, source_row, line.text, PREAMBLE_REASON))
                continue
            if _FOOTER.fullmatch(key):
                skipped.append(ReportLine(page.number, source_row, line.text, FOOTER_REASON))
                previous_open = False
                continue
            if _SUMMARY.fullmatch(key):
                skipped.append(ReportLine(page.number, source_row, line.text, SUMMARY_REASON))
                previous_open = False
                continue

            texts = _column_texts(line, layout)
            product = _field_index(layout, "product")
            if previous_open and rows and rows[-1].product is not None and set(texts) == {product}:
                rows[-1] = _append_name(rows[-1], texts[product], _raw_position(layout, product))
                continue
            rows.append(_data_row(line, layout, source_row, page.number, date_order, period))
            previous_open = True

    ocr_pages = extraction.ocr_pages
    if layout is None:
        if ocr_pages:
            return SalesPdfResult(status=STATUS_OCR_REQUIRED, page_count=extraction.page_count, ocr_pages=ocr_pages)
        raise SalesImportError(
            "Intestazioni non riconosciute: il PDF deve contenere le colonne prodotto e quantità",
            422,
        )
    if not rows:
        if ocr_pages:
            return SalesPdfResult(status=STATUS_OCR_REQUIRED, page_count=extraction.page_count, ocr_pages=ocr_pages)
        raise SalesImportError("Il PDF non contiene righe di dati", 422)
    if len(rows) > active.max_transactions:
        raise SalesImportError(f"Il PDF supera {active.max_transactions} righe", 422)
    if ocr_pages:
        notes.append(INCOMPLETE_NOTE)

    return SalesPdfResult(
        status=STATUS_PARTIAL if ocr_pages else STATUS_PARSED,
        page_count=extraction.page_count,
        rows=tuple(rows),
        header=tuple(column.label for column in layout if column.kind != _STAFF),
        skipped=tuple(skipped),
        notes=tuple(dict.fromkeys(notes)),
        ocr_pages=ocr_pages,
        period_text=period_text,
    )


def _key(text: str) -> str:
    return _normalize_header(text.replace(":", " "))


def _header_field(key: str) -> str | None:
    for field, aliases in HEADER_ALIASES.items():
        if key in aliases:
            return field
    return None


def _detect_header(lines: list[Row], index: int) -> tuple[tuple[_Column, ...] | None, int]:
    """Riconosce un'intestazione su una riga o su due righe consecutive.

    Restituisce il layout (o None) e il numero di righe consumate. La coppia è
    usata solo se le righe non contengono cifre e riconosce più colonne della
    sola prima riga, così da non assorbire dati o titoli.
    """
    line = lines[index]
    single = _columns(line.words, line.height)
    if index + 1 < len(lines):
        following = lines[index + 1]
        if not _HAS_DIGIT.search(line.text) and not _HAS_DIGIT.search(following.text):
            pair = _columns(line.words + following.words, line.height)
            if _is_header(pair) and not _duplicate_fields(pair) and _score(pair) > _score(single):
                return _finish_header(pair), 2
    if _is_header(single):
        return _finish_header(single), 1
    return None, 1


def _columns(words: tuple[Word, ...], height: float) -> tuple[_Column, ...]:
    columns: list[_Column] = []
    for group in _split_words(words, HEADER_GAP_RATIO * height):
        ordered = sorted(group, key=lambda word: (word.y0, word.x0))
        label = " ".join(word.text for word in ordered)
        key = _key(label)
        field = _header_field(key)
        # Le etichette generiche vanno controllate prima degli alias, che contengono "valore" e "importo".
        if key in BARE_PRICE_LABELS:
            kind, field = _BARE, None
        elif key in UNIT_PRICE_LABELS:
            kind, field = _PRICE, None
        elif key in REVENUE_LABELS:
            kind, field = _FIELD, "total"
        elif field is not None:
            kind = _FIELD
        elif key in STAFF_LABELS:
            kind, field = _STAFF, None
        else:
            kind, field = _UNKNOWN, None
        columns.append(
            _Column(label, kind, field, min(word.x0 for word in group), max(word.x1 for word in group))
        )
    return tuple(columns)


def _is_header(columns: tuple[_Column, ...]) -> bool:
    fields = {column.field for column in columns}
    return "product" in fields and "quantity" in fields


def _score(columns: tuple[_Column, ...]) -> int:
    # Le etichette generiche non contano: "Prezzo" da solo non dice se è unitario o totale.
    return sum(column.kind in (_FIELD, _PRICE, _STAFF) for column in columns)


def _duplicate_fields(columns: tuple[_Column, ...]) -> list[str]:
    found = [column.field for column in columns if column.field is not None]
    return [FIELD_LABELS[field] for field in FIELDS if found.count(field) > 1]


def _finish_header(columns: tuple[_Column, ...]) -> tuple[_Column, ...]:
    ambiguous = _duplicate_fields(columns)
    if ambiguous:
        raise SalesImportError(
            "Colonne ambigue per: " + ", ".join(ambiguous) + ". Controlla le intestazioni del report.",
            422,
        )
    # Un prezzo generico accanto a un totale è il prezzo unitario; senza totale resta ambiguo.
    has_total = any(column.field == "total" for column in columns)
    return tuple(
        replace(column, kind=_PRICE if has_total else _AMBIGUOUS) if column.kind == _BARE else column
        for column in columns
    )


def _split_words(words: tuple[Word, ...], gap: float) -> list[list[Word]]:
    ordered = sorted(words, key=lambda word: word.x0)
    groups = [[ordered[0]]]
    right = ordered[0].x1
    for word in ordered[1:]:
        if word.x0 - right > gap:
            groups.append([word])
        else:
            groups[-1].append(word)
        right = max(right, word.x1)
    return groups


def _column_index(word: Word, layout: tuple[_Column, ...]) -> int:
    best: int | None = None
    best_overlap = 0.0
    for index, column in enumerate(layout):
        overlap = min(word.x1, column.x1) - max(word.x0, column.x0)
        if overlap > best_overlap:
            best, best_overlap = index, overlap
    if best is not None:
        return best
    return min(
        range(len(layout)),
        key=lambda index: max(layout[index].x0 - word.x1, word.x0 - layout[index].x1, 0.0),
    )


def _column_texts(line: Row, layout: tuple[_Column, ...]) -> dict[int, str]:
    words_by_column: dict[int, list[str]] = {}
    for word in sorted(line.words, key=lambda item: item.x0):
        words_by_column.setdefault(_column_index(word, layout), []).append(word.text)
    return {index: " ".join(words) for index, words in words_by_column.items()}


def _field_index(layout: tuple[_Column, ...], field: str) -> int:
    return next(index for index, column in enumerate(layout) if column.field == field)


def _raw_position(layout: tuple[_Column, ...], index: int) -> int:
    # Il vettore raw contiene solo le colonne non di personale, come in _data_row.
    return sum(column.kind != _STAFF for column in layout[:index])


def _append_name(row: SalesRow, text: str, position: int) -> SalesRow:
    raw = list(row.raw)
    raw[position] = f"{raw[position]} {text}".strip()
    return replace(
        row,
        product=f"{row.product} {text}".strip(),
        raw=tuple(raw),
        issues=(*row.issues, NAME_CONTINUATION_ISSUE),
    )


def _data_row(
    line: Row,
    layout: tuple[_Column, ...],
    source_row: int,
    page: int,
    date_order: str | None,
    period: tuple | None,
) -> SalesRow:
    texts = _column_texts(line, layout)
    kept = [index for index, column in enumerate(layout) if column.kind != _STAFF]
    cells: list[tuple] = []
    raw: list[str] = []
    ambiguous_issues: list[str] = []
    for index in kept:
        column = layout[index]
        text = texts.get(index, "")
        raw.append(text)
        # I prezzi unitari e le colonne ambigue restano nel valore originale ma non diventano ricavi.
        if column.kind in (_PRICE, _AMBIGUOUS) or not text:
            cells.append(bank_excel.EMPTY_CELL)
            if column.kind == _AMBIGUOUS and text:
                ambiguous_issues.append(f"{AMBIGUOUS_VALUE_ISSUE} ({column.label})")
        else:
            cells.append(("text", text))

    columns = {layout[index].field: position for position, index in enumerate(kept) if layout[index].field}
    names = tuple(layout[index].label for index in kept)
    row = _build_row(
        _Line(source_row, tuple(cells), tuple(raw)),
        columns,
        len(cells),
        names,
        date_order,
        required_fields=PDF_REQUIRED_FIELDS,
    )

    numeric = [columns[field] for field in ("quantity", "total") if field in columns]
    issues = list(row.issues)
    if all(cells[position] == bank_excel.EMPTY_CELL for position in numeric):
        issues.append(NO_NUMBERS_ISSUE)
    issues.extend(ambiguous_issues)

    start, end = row.period_start, row.period_end
    if period is not None and start is None and end is None:
        start, end = period
        if row.sale_date is not None and not start <= row.sale_date <= end:
            issues.append("data fuori dal periodo indicato")

    return replace(
        row,
        source_page=page,
        period_start=start,
        period_end=end,
        issues=tuple(issues),
    )


def _find_period(lines: list[str], date_order: str | None, notes: list[str]) -> tuple[str | None, tuple | None]:
    """Restituisce il testo originale del periodo e, se interpretabile, le sue date."""
    for text in lines:
        bounds = _PERIOD_IT.search(text) or _PERIOD_EN.search(text) or _PERIOD_RANGE.search(text)
        if bounds is None and _PERIOD_LABEL.search(text) is None:
            continue
        period_text = text.strip()
        if bounds is None:
            return period_text, None
        try:
            start = _parse_date_text(bounds[1].strip(".,;"), date_order)
            end = _parse_date_text(bounds[2].strip(".,;"), date_order)
        except ValueError as exc:
            notes.append(f"periodo non interpretabile, conservato come testo: {exc}")
            return period_text, None
        if start > end:
            notes.append("periodo non valido: inizio successivo alla fine")
            return period_text, None
        return period_text, (start, end)
    return None, None
