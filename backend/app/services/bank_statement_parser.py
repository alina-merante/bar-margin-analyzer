"""Interpretazione dei movimenti di un estratto conto a partire da parole con coordinate.

Il parser lavora su `PageContent` e non sa se il testo arriva da un PDF nativo
o da OCR. Non assume un layout unico: riconosce la riga di intestazione della
tabella (anche su due righe e ripetuta a ogni pagina) e da lì ricava le colonne.
Se la struttura non è riconosciuta non produce movimenti e lo segnala.

Principi:
- gli importi sono sempre `Decimal`, con il segno (negativo = uscita);
- nessun dato mancante viene inventato e nessun dato ambiguo viene corretto in
  silenzio: i dubbi sono segnalati come `FieldIssue` e le righe non
  interpretabili finiscono in `invalid_rows`;
- i movimenti identici non vengono mai eliminati, solo segnalati;
- il testo dei documenti non viene scritto nei log.
"""

from __future__ import annotations

import datetime as dt
import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Sequence

from app.services.bank_statement_common import (
    BankStatementError,
    PageContent,
    StatementLimits,
    Word,
    clean_text,
    get_default_limits,
)

MAX_ABSOLUTE_AMOUNT = Decimal(10) ** 10
YEAR_RANGE = (1990, 2100)

# Tolleranze geometriche, in punti PDF.
ROW_TOLERANCE_RATIO = 0.5
HEADER_CELL_GAP = 6.0
DATE_COLUMN_TOLERANCE = 14.0
AMOUNT_ZONE_MARGIN = 4.0
AMBIGUOUS_COLUMN_MARGIN = 12.0
CONTINUATION_MAX_GAP_RATIO = 3.0
SIGN_JOIN_GAP = 10.0

REVIEW = "review"
INFO = "info"

# Stati di completezza dell'estrazione.
COMPLETE = "complete"
PARTIAL = "partial"
REQUIRES_OCR = "requires_ocr"
UNRECOGNIZED = "unrecognized"

BALANCE_OK = "ok"
BALANCE_MISMATCH = "mismatch"
BALANCE_NOT_AVAILABLE = "not_available"


# --------------------------------------------------------------------------- #
# Risultato
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class FieldIssue:
    field: str
    code: str
    message: str
    severity: str = REVIEW

    def to_dict(self) -> dict:
        return {
            "field": self.field,
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
        }


@dataclass(frozen=True)
class StatementWarning:
    code: str
    message: str
    page: int | None = None
    severity: str = "warning"

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "page": self.page,
            "severity": self.severity,
        }


@dataclass
class ParsedTransaction:
    page: int
    booking_date: dt.date
    value_date: dt.date | None
    description: str
    amount: Decimal
    running_balance: Decimal | None
    bbox: tuple[float, float, float, float]
    flags: list[FieldIssue] = field(default_factory=list)
    unsigned_amount: bool = False

    @property
    def needs_review(self) -> bool:
        return any(flag.severity == REVIEW for flag in self.flags)

    @property
    def fields_to_verify(self) -> list[str]:
        fields: list[str] = []
        for flag in self.flags:
            if flag.severity == REVIEW and flag.field not in fields:
                fields.append(flag.field)
        return fields

    def to_dict(self) -> dict:
        return {
            "page": self.page,
            "booking_date": self.booking_date.isoformat(),
            "value_date": self.value_date.isoformat() if self.value_date else None,
            "description": self.description,
            "amount": format(self.amount, "f"),
            "running_balance": (
                format(self.running_balance, "f")
                if self.running_balance is not None
                else None
            ),
            "bbox": list(self.bbox),
            "needs_review": self.needs_review,
            "fields_to_verify": self.fields_to_verify,
            "flags": [flag.to_dict() for flag in self.flags],
        }


@dataclass(frozen=True)
class InvalidRow:
    page: int
    text: str
    code: str
    message: str
    bbox: tuple[float, float, float, float]

    def to_dict(self) -> dict:
        return {
            "page": self.page,
            "text": self.text,
            "code": self.code,
            "message": self.message,
            "bbox": list(self.bbox),
        }


@dataclass(frozen=True)
class StatementBalances:
    opening: Decimal | None = None
    closing: Decimal | None = None
    period_start: dt.date | None = None
    period_end: dt.date | None = None
    total_debits: Decimal | None = None
    total_credits: Decimal | None = None

    def to_dict(self) -> dict:
        def money(value: Decimal | None) -> str | None:
            return format(value, "f") if value is not None else None

        return {
            "opening": money(self.opening),
            "closing": money(self.closing),
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "total_debits": money(self.total_debits),
            "total_credits": money(self.total_credits),
        }


@dataclass(frozen=True)
class BalanceCheck:
    status: str = BALANCE_NOT_AVAILABLE
    expected: Decimal | None = None
    actual: Decimal | None = None
    difference: Decimal | None = None
    debit_credit_inversion_suspected: bool = False
    totals_status: str = BALANCE_NOT_AVAILABLE
    running_balance_status: str = BALANCE_NOT_AVAILABLE

    def to_dict(self) -> dict:
        def money(value: Decimal | None) -> str | None:
            return format(value, "f") if value is not None else None

        return {
            "status": self.status,
            "expected": money(self.expected),
            "actual": money(self.actual),
            "difference": money(self.difference),
            "debit_credit_inversion_suspected": self.debit_credit_inversion_suspected,
            "totals_status": self.totals_status,
            "running_balance_status": self.running_balance_status,
        }


@dataclass
class StatementParseResult:
    layout_recognized: bool
    page_count: int
    transactions: list[ParsedTransaction]
    invalid_rows: list[InvalidRow]
    warnings: list[StatementWarning]
    balances: StatementBalances
    balance_check: BalanceCheck
    ocr_pages: tuple[int, ...]
    completeness: str

    @property
    def requires_ocr(self) -> bool:
        return bool(self.ocr_pages)

    @property
    def needs_review(self) -> bool:
        return (
            self.completeness != COMPLETE
            or any(
                warning.severity != INFO
                for warning in self.warnings
            )
            or any(
                transaction.needs_review
                for transaction in self.transactions
            )
        )

    def to_dict(self) -> dict:
        return {
            "layout_recognized": self.layout_recognized,
            "page_count": self.page_count,
            "completeness": self.completeness,
            "needs_review": self.needs_review,
            "requires_ocr": self.requires_ocr,
            "ocr_pages": list(self.ocr_pages),
            "balances": self.balances.to_dict(),
            "balance_check": self.balance_check.to_dict(),
            "transactions": [item.to_dict() for item in self.transactions],
            "invalid_rows": [row.to_dict() for row in self.invalid_rows],
            "warnings": [warning.to_dict() for warning in self.warnings],
        }


# --------------------------------------------------------------------------- #
# Testo, importi e date
# --------------------------------------------------------------------------- #


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", stripped).split())


_CURRENCY = re.compile(r"€|\beur\b|\beuro\b", re.IGNORECASE)
_CURRENCY_WORDS = {"€", "eur", "euro"}
_NUMERIC_CORE = re.compile(r"^\d[\d.,'’]*$")
_SIGN_WORDS = {"-", "+", "−", "–"}


@dataclass(frozen=True)
class AmountToken:
    value: Decimal | None
    explicit_sign: str | None = None
    ambiguous: bool = False
    integer_only: bool = False
    error: str | None = None

    @property
    def signed(self) -> Decimal | None:
        if self.value is None:
            return None
        return -self.value if self.explicit_sign == "-" else self.value


def _invalid_amount(sign: str | None, code: str) -> AmountToken:
    return AmountToken(value=None, explicit_sign=sign, error=code)


def parse_amount_text(text: str) -> AmountToken | None:
    """Interpreta un importo scritto in formato italiano o internazionale.

    Restituisce None se il testo non ha forma numerica. `value` è sempre il
    modulo; il segno scritto è in `explicit_sign`. `1.234` o `1,234` (tre cifre
    dopo un unico separatore) sono ambigui: si legge il separatore come migliaia
    e l'importo è segnalato come ambiguo.
    """
    raw = _CURRENCY.sub("", text.strip().replace("−", "-").replace("–", "-")).strip()
    if not raw:
        return None

    leading = trailing = None
    if raw.startswith("(") and raw.endswith(")"):
        leading = "-"
        raw = raw[1:-1].strip()
    if raw[:1] in ("+", "-"):
        leading = raw[0] if leading is None else leading
        raw = raw[1:].strip()
    if raw[-1:] in ("+", "-"):
        trailing = raw[-1]
        raw = raw[:-1].strip()
    if not _NUMERIC_CORE.match(raw):
        return None

    sign = leading or trailing
    if leading and trailing:
        return _invalid_amount(sign, "importo_non_valido")

    if "'" in raw or "’" in raw:
        grouped = raw.replace("’", "'")
        if not re.fullmatch(
            r"\d{1,3}(?:'\d{3})+(?:[.,]\d{1,2})?",
            grouped,
        ):
            return _invalid_amount(sign, "importo_non_valido")

    core = raw.replace("'", "").replace("’", "")
    dots, commas = core.count("."), core.count(",")
    ambiguous = False
    integer_only = False

    if dots == 0 and commas == 0:
        integer_text, fraction = core, ""
        integer_only = True
    elif dots and commas:
        last = max(core.rfind("."), core.rfind(","))
        decimal_separator = core[last]
        thousands_separator = "." if decimal_separator == "," else ","
        integer_text, fraction = core[:last], core[last + 1 :]
        if (
            core.count(decimal_separator) != 1
            or not re.fullmatch(
                rf"\d{{1,3}}(?:{re.escape(thousands_separator)}\d{{3}})+", integer_text
            )
            or not 1 <= len(fraction) <= 2
        ):
            return _invalid_amount(sign, "importo_non_valido")
        integer_text = integer_text.replace(thousands_separator, "")
    else:
        separator = "." if dots else ","
        parts = core.split(separator)
        if len(parts) > 2:
            if not (
                1 <= len(parts[0]) <= 3 and all(len(part) == 3 for part in parts[1:])
            ):
                return _invalid_amount(sign, "importo_non_valido")
            integer_text, fraction = "".join(parts), ""
            integer_only = True
        else:
            integer_text, fraction = parts
            if len(fraction) in (1, 2):
                pass
            elif len(fraction) == 3 and 1 <= len(integer_text) <= 3:
                integer_text, fraction, ambiguous = integer_text + fraction, "", True
            else:
                return _invalid_amount(sign, "importo_non_valido")

    value = Decimal(f"{integer_text}.{fraction}" if fraction else integer_text)
    if value >= MAX_ABSOLUTE_AMOUNT:
        return _invalid_amount(sign, "importo_fuori_intervallo")
    return AmountToken(
        value=value.quantize(Decimal("0.01")),
        explicit_sign=sign,
        ambiguous=ambiguous,
        integer_only=integer_only and not ambiguous,
    )


@dataclass(frozen=True)
class RawDate:
    first: int
    second: int
    third: int | None
    kind: str  # "iso" | "dmy4" | "dmy2" | "dm"


_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DMY_DATE = re.compile(r"^(\d{1,2})([/.\-])(\d{1,2})\2(\d{4}|\d{2})$")
_DM_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})$")


def parse_date_token(text: str) -> RawDate | None:
    match = _ISO_DATE.match(text)
    if match:
        return RawDate(int(match[1]), int(match[2]), int(match[3]), "iso")
    match = _DMY_DATE.match(text)
    if match:
        kind = "dmy4" if len(match[4]) == 4 else "dmy2"
        return RawDate(int(match[1]), int(match[3]), int(match[4]), kind)
    match = _DM_DATE.match(text)
    if match:
        return RawDate(int(match[1]), int(match[2]), None, "dm")
    return None


_PERIOD = re.compile(
    r"(?:\bdal\b|\bda\b|\bperiodo\b|\bfrom\b)\D{0,25}?"
    r"(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{2}-\d{2})"
    r"\s*(?:\bal\b|\ba\b|-|–|\bto\b)\s*"
    r"(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)


def _plain_date(text: str) -> dt.date | None:
    raw = parse_date_token(text)
    if raw is None or raw.third is None:
        return None
    if raw.kind == "iso":
        year, month, day = raw.first, raw.second, raw.third
    else:
        day, month = raw.first, raw.second
        year = raw.third + 2000 if raw.kind == "dmy2" else raw.third
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _scan_period(text: str) -> tuple[dt.date, dt.date] | None:
    match = _PERIOD.search(text)
    if match is None:
        return None
    start, end = _plain_date(match.group(1)), _plain_date(match.group(2))
    if start is None or end is None or start > end:
        return None
    return start, end


# --------------------------------------------------------------------------- #
# Righe e intestazioni
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Row:
    page: int
    words: tuple[Word, ...]
    y: float
    height: float

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (
            min(word.x0 for word in self.words),
            min(word.y0 for word in self.words),
            max(word.x1 for word in self.words),
            max(word.y1 for word in self.words),
        )


def _cluster_rows(page: PageContent) -> list[Row]:
    words = [word for word in page.words if word.text]
    if not words:
        return []
    heights = [word.height for word in words if word.height > 0]
    median_height = statistics.median(heights) if heights else 8.0
    tolerance = ROW_TOLERANCE_RATIO * median_height

    ordered = sorted(words, key=lambda word: (word.y_center, word.x0))
    groups: list[list[Word]] = [[ordered[0]]]
    total = ordered[0].y_center
    center = total
    for word in ordered[1:]:
        if abs(word.y_center - center) <= tolerance:
            groups[-1].append(word)
            total += word.y_center
            center = total / len(groups[-1])
        else:
            groups.append([word])
            total = center = word.y_center

    rows = []
    for group in groups:
        group.sort(key=lambda word: word.x0)
        rows.append(
            Row(
                page=page.number,
                words=tuple(group),
                y=sum(word.y_center for word in group) / len(group),
                height=statistics.median(
                    [word.height for word in group if word.height > 0] or [median_height]
                ),
            )
        )
    return rows


_HEADER_PHRASES = {
    "date": (
        "data contabile", "data operazione", "data registrazione", "data movimento",
        "data op", "data reg", "data contab", "data operaz", "data", "booking date", "date",
    ),
    "value_date": ("data valuta", "valuta", "data val", "value date"),
    "description": (
        "descrizione", "descrizione operazione", "descrizione movimento", "causale",
        "causale operazione", "dettaglio", "dettagli", "dettaglio movimento",
        "operazione", "operazioni", "movimenti", "description", "details", "narrative",
    ),
    "amount": ("importo", "importi", "importo eur", "importo euro", "importo in euro", "amount"),
    "debit": (
        "dare", "addebiti", "addebito", "uscite", "debit", "debiti", "importo dare",
        "importi in dare", "dare eur",
    ),
    "credit": (
        "avere", "accrediti", "accredito", "entrate", "credit", "crediti", "importo avere",
        "importi in avere", "avere eur",
    ),
    "balance": (
        "saldo", "saldo progressivo", "saldo contabile", "saldo eur", "balance",
        "saldo disponibile",
    ),
}
_PHRASE_KIND = {phrase: kind for kind, phrases in _HEADER_PHRASES.items() for phrase in phrases}
_PHRASES_BY_LENGTH = sorted(_PHRASE_KIND, key=len, reverse=True)
_AMOUNT_KINDS = ("amount", "debit", "credit", "balance")
_DATE_KINDS = ("date", "value_date")


def _classify_header_cell(text: str) -> str | None:
    normalized = _normalize(text)
    if normalized in _PHRASE_KIND:
        return _PHRASE_KIND[normalized]
    for phrase in _PHRASES_BY_LENGTH:
        if normalized.startswith(phrase + " "):
            return _PHRASE_KIND[phrase]
    return None


@dataclass(frozen=True)
class Column:
    kind: str
    x0: float
    x1: float


@dataclass(frozen=True)
class Layout:
    columns: tuple[Column, ...]

    def of_kind(self, *kinds: str) -> list[Column]:
        return [column for column in self.columns if column.kind in kinds]

    @property
    def amount_zone_left(self) -> float:
        return min(column.x0 for column in self.of_kind(*_AMOUNT_KINDS))

    @property
    def description_left(self) -> float:
        description = self.of_kind("description")
        if description:
            return description[0].x0
        date_columns = self.of_kind(*_DATE_KINDS)
        return max(column.x1 for column in date_columns)


_AMBIGUOUS_HEADER = "ambiguous"


def _has_digits(row: Row) -> bool:
    return any(char.isdigit() for word in row.words for char in word.text)


def _header_from_band(rows: Sequence[Row]) -> Layout | str | None:
    words = sorted(
        ((index, word) for index, row in enumerate(rows) for word in row.words),
        key=lambda item: (item[1].x0, item[0]),
    )
    clusters: list[list[tuple[int, Word]]] = []
    cluster_end = float("-inf")
    for index, word in words:
        if clusters and word.x0 <= cluster_end + HEADER_CELL_GAP:
            clusters[-1].append((index, word))
            cluster_end = max(cluster_end, word.x1)
        else:
            clusters.append([(index, word)])
            cluster_end = word.x1

    columns = []
    for cluster in clusters:
        cluster.sort(key=lambda item: (item[0], item[1].x0))
        text = " ".join(word.text for _index, word in cluster)
        kind = _classify_header_cell(text)
        if kind is not None:
            columns.append(
                Column(
                    kind,
                    min(word.x0 for _i, word in cluster),
                    max(word.x1 for _i, word in cluster),
                )
            )

    kinds = Counter(column.kind for column in columns)
    has_amount = any(kinds[kind] for kind in ("amount", "debit", "credit"))
    if not kinds["date"] or not has_amount:
        return None
    duplicated = any(count > 1 for kind, count in kinds.items() if kind != "description")
    mixed_amounts = kinds["amount"] and (kinds["debit"] or kinds["credit"])
    if duplicated or mixed_amounts:
        return _AMBIGUOUS_HEADER
    return Layout(tuple(columns))


def _try_header(rows: Sequence[Row], index: int) -> tuple[Layout | str, int] | None:
    row = rows[index]
    if len(row.words) < 2 or _has_digits(row):
        return None

    attempts: list[tuple[tuple[Row, ...], int]] = []
    if index + 1 < len(rows):
        following = rows[index + 1]
        if following.y - row.y <= 2.2 * row.height and not _has_digits(following):
            attempts.append(((row, following), 2))
    attempts.append(((row,), 1))

    ambiguous = None
    for band, consumed in attempts:
        result = _header_from_band(band)
        if isinstance(result, Layout):
            return result, consumed
        if result is not None and ambiguous is None:
            ambiguous = (result, consumed)
    return ambiguous


# --------------------------------------------------------------------------- #
# Righe speciali (saldi, riepiloghi, elementi di pagina)
# --------------------------------------------------------------------------- #

_OPENING_LABEL = re.compile(
    r"^(saldo (contabile |disponibile )?(iniziale|precedente|apertura|di apertura|"
    r"a inizio periodo|inizio periodo|a inizio mese)|opening balance|previous balance|"
    r"balance brought forward)\b"
)
_CLOSING_LABEL = re.compile(
    r"^(nuovo saldo|saldo (contabile |disponibile )?(finale|di chiusura|chiusura|"
    r"a fine periodo|fine periodo|a fine mese)|closing balance|ending balance|"
    r"final balance)\b"
)
_CARRY_LABEL = re.compile(r"^(saldo )?(a riportare|da riportare|riporto|segue)\b")
_DEBIT_TOTAL_LABEL = re.compile(
    r"^totale (movimenti |importi )?(in )?(dare|addebiti|uscite)\b|^total debits\b"
)
_CREDIT_TOTAL_LABEL = re.compile(
    r"^totale (movimenti |importi )?(in )?(avere|accrediti|entrate)\b|^total credits\b"
)
_SUMMARY_LABEL = re.compile(r"^(totale|totali|riepilogo|totals?)\b")
_UNQUALIFIED_BALANCE = re.compile(r"^(saldo|balance)\b")
_PAGE_FURNITURE = re.compile(
    r"^(pagina|pag|page) \d+( (di |of )?\d+)?$|^(continua|continued)\b"
)


@dataclass
class _Draft:
    page: int
    raw_date: RawDate
    raw_value: RawDate | None
    description_parts: list[str]
    amount: Decimal | None
    running_balance: Decimal | None
    bbox: list[float]
    flags: list[FieldIssue]
    texts: list[str]
    last_row_y: float
    unsigned_amount: bool = False


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #


class _Parser:
    def __init__(self, limits: StatementLimits) -> None:
        self.limits = limits
        self.layout: Layout | None = None
        self.last_layout: Layout | None = None
        self.count_candidates = False
        self.layout_ever = False
        self.drafts: list[_Draft] = []
        self.invalid_rows: list[InvalidRow] = []
        self.warnings: list[StatementWarning] = []
        self.ocr_pages: list[int] = []
        self.current: _Draft | None = None
        self.opening: list[Decimal] = []
        self.closing: list[Decimal] = []
        self.total_debits: list[Decimal] = []
        self.total_credits: list[Decimal] = []
        self.period: tuple[dt.date, dt.date] | None = None
        self.uninterpreted_pages: list[int] = []
        self.single_amount_layout = False

    # -- avvisi e righe non valide ------------------------------------------ #

    def warn(self, code: str, message: str, page: int | None = None, severity: str = "warning") -> None:
        self.warnings.append(StatementWarning(code, message, page, severity))

    def invalid(self, row_text: str, page: int, code: str, message: str, bbox) -> None:
        self.invalid_rows.append(
            InvalidRow(page, clean_text(row_text), code, message, tuple(bbox))
        )

    # -- pagine -------------------------------------------------------------- #

    def feed_page(self, page: PageContent) -> None:
        # Un movimento non prosegue mai nella pagina successiva: le righe in
        # cima a una pagina sono spesso intestazioni o dati della banca.
        self.current = None
        if page.needs_ocr:
            self.ocr_pages.append(page.number)
            return

        rows = _cluster_rows(page)
        median_height = statistics.median([row.height for row in rows]) if rows else 8.0
        has_header = any(_try_header(rows, index) is not None for index in range(len(rows)))

        self.layout = None if has_header else self.last_layout
        self.count_candidates = not has_header and self.last_layout is None
        if self.layout is not None:
            self.warn(
                "intestazione_non_ripetuta",
                "L'intestazione della tabella non è ripetuta in questa pagina: "
                "è stata usata quella delle pagine precedenti.",
                page.number,
                INFO,
            )

        uninterpreted = False
        index = 0
        while index < len(rows):
            header = _try_header(rows, index)
            if header is not None:
                layout, consumed = header
                self.current = None
                if isinstance(layout, Layout):
                    self.layout = self.last_layout = layout
                    self.layout_ever = True
                    self.count_candidates = False
                    if layout.of_kind("amount"):
                        self.single_amount_layout = True
                else:
                    self.layout = self.last_layout = None
                    self.count_candidates = True
                    self.warn(
                        "intestazione_ambigua",
                        "L'intestazione della tabella dei movimenti non è chiara: "
                        "alcune colonne sono ripetute o in conflitto.",
                        page.number,
                    )
                index += consumed
                continue

            if self.process_row(rows[index], median_height):
                uninterpreted = True
            index += 1

        if uninterpreted:
            self.uninterpreted_pages.append(page.number)
            self.warn(
                "pagina_non_interpretata",
                "In questa pagina ci sono righe che sembrano movimenti ma la "
                "struttura della tabella non è stata riconosciuta.",
                page.number,
            )

    # -- righe ---------------------------------------------------------------- #

    def process_row(self, row: Row, median_height: float) -> bool:
        """Elabora una riga. Restituisce True se sembra un movimento non interpretabile."""
        if self.period is None:
            self.period = _scan_period(row.text)

        label = _normalize(
            " ".join(word.text for word in row.words if parse_date_token(word.text) is None)
        )
        if self.layout is not None:
            has_booking_date = any(
                parse_date_token(word.text) is not None
                and (column := self.nearest_date_column(word)) is not None
                and column.kind == "date"
                for word in row.words
            )

            if has_booking_date:
                self.process_table_row(row, label, median_height)
                return False

        if _PAGE_FURNITURE.match(label):
            return False

        if self.handle_special_row(row, label):
            self.current = None
            return False

        if self.layout is None:
            if not self.count_candidates:
                return False
            first_is_date = parse_date_token(row.words[0].text) is not None
            has_amount = any(
                parse_amount_text(word.text) is not None
                for word in row.words[1:]
                if parse_date_token(word.text) is None
            )

            if first_is_date and has_amount:
                self.invalid(
                    row.text,
                    row.page,
                    "movimento_non_interpretato",
                    "Possibile movimento bancario: verificare manualmente "
                    "data, descrizione e importo.",
                    row.bbox,
                )
                return True

            return False

        self.process_table_row(row, label, median_height)
        return False

    def handle_special_row(self, row: Row, label: str) -> bool:
        rightmost_amount = self.rightmost_amount(row)
        has_booking_date = self.layout is not None and any(
            parse_date_token(word.text) is not None
            and self.nearest_date_column(word) is not None
            for word in row.words
        )

        if _OPENING_LABEL.match(label):
            if rightmost_amount is not None:
                self.opening.append(rightmost_amount)
            else:
                self.warn("saldo_non_leggibile", "Un saldo iniziale è presente ma non è leggibile.", row.page)
            return True
        if _CLOSING_LABEL.match(label):
            if rightmost_amount is not None:
                self.closing.append(rightmost_amount)
            else:
                self.warn("saldo_non_leggibile", "Un saldo finale è presente ma non è leggibile.", row.page)
            return True
        if _DEBIT_TOTAL_LABEL.match(label):
            if rightmost_amount is not None:
                self.total_debits.append(abs(rightmost_amount))
            else:
                self.warn(
                    "totale_non_leggibile",
                    "Il totale dare non è leggibile con certezza.",
                    row.page,
                )
            return True
        if _CREDIT_TOTAL_LABEL.match(label):
            if rightmost_amount is not None:
                self.total_credits.append(abs(rightmost_amount))
            else:
                self.warn(
                    "totale_non_leggibile",
                    "Il totale avere non è leggibile con certezza.",
                    row.page,
                )
            return True
        if _SUMMARY_LABEL.match(label) or _CARRY_LABEL.match(label):
            return True
        if _UNQUALIFIED_BALANCE.match(label) and not has_booking_date:
            self.warn(
                "saldo_non_classificato",
                "È presente un saldo che non è stato riconosciuto come iniziale o finale.",
                row.page,
                INFO,
            )
            return True
        return False

    @staticmethod
    def rightmost_amount(row: Row) -> Decimal | None:
        words = _Parser.join_signs(
            sorted(row.words, key=lambda item: item.x0)
        )

        for word in sorted(words, key=lambda item: item.x1, reverse=True):
            token = parse_amount_text(word.text)

            if token is not None:
                if token.error is not None or token.ambiguous:
                    return None
                return token.signed

        return None

    # -- colonne ------------------------------------------------------------- #

    def nearest_date_column(self, word: Word) -> Column | None:
        assert self.layout is not None
        best: tuple[float, Column] | None = None
        for column in self.layout.of_kind(*_DATE_KINDS):
            distance = min(
                abs(word.x0 - column.x0),
                abs(word.x_center - (column.x0 + column.x1) / 2),
                abs(word.x1 - column.x1),
            )
            if distance <= DATE_COLUMN_TOLERANCE and (best is None or distance < best[0]):
                best = (distance, column)
        return best[1] if best else None

    def amount_column(self, word: Word) -> tuple[Column, bool]:
        assert self.layout is not None
        scored = sorted(
            (
                min(
                    abs(word.x0 - column.x0),
                    abs(word.x_center - (column.x0 + column.x1) / 2),
                    abs(word.x1 - column.x1),
                ),
                position,
                column,
            )
            for position, column in enumerate(self.layout.of_kind(*_AMOUNT_KINDS))
        )
        ambiguous = len(scored) > 1 and scored[1][0] - scored[0][0] < AMBIGUOUS_COLUMN_MARGIN
        return scored[0][2], ambiguous

    @staticmethod
    def join_signs(words: Sequence[Word]) -> list[Word]:
        joined: list[Word] = []
        index = 0
        while index < len(words):
            word = words[index]
            following = words[index + 1] if index + 1 < len(words) else None
            if (
                word.text in _SIGN_WORDS
                and following is not None
                and following.x0 - word.x1 <= SIGN_JOIN_GAP
                and (token := parse_amount_text(following.text)) is not None
                and token.explicit_sign is None
            ):
                joined.append(
                    Word(word.text + following.text, word.x0, min(word.y0, following.y0), following.x1, max(word.y1, following.y1))
                )
                index += 2
                continue
            joined.append(word)
            index += 1
        return joined

    # -- riga della tabella ------------------------------------------------- #

    def process_table_row(self, row: Row, label: str, median_height: float) -> None:
        layout = self.layout
        assert layout is not None
        words = self.join_signs(row.words)

        dates: dict[str, tuple[Word, RawDate]] = {}
        amounts: list[tuple[Word, AmountToken, Column, bool]] = []
        description: list[str] = []
        zone_left = layout.amount_zone_left - AMOUNT_ZONE_MARGIN

        for word in words:
            raw_date = parse_date_token(word.text)
            if raw_date is not None:
                column = self.nearest_date_column(word)
                if column is not None and column.kind not in dates:
                    dates[column.kind] = (word, raw_date)
                    continue
            if word.x1 >= zone_left:
                if word.text.lower() in _CURRENCY_WORDS:
                    continue
                token = parse_amount_text(word.text)
                if token is not None:
                    column, uncertain = self.amount_column(word)
                    amounts.append((word, token, column, uncertain))
                    continue
            description.append(word.text)

        row_bbox = row.bbox
        text = row.text

        if "date" not in dates:
            self.process_undated_row(row, dates, amounts, description, text, median_height)
            return

        draft = _Draft(
            page=row.page,
            raw_date=dates["date"][1],
            raw_value=dates["value_date"][1] if "value_date" in dates else None,
            description_parts=description,
            amount=None,
            running_balance=None,
            bbox=list(row_bbox),
            flags=[],
            texts=[text],
            last_row_y=row.y,
        )
        error = self.apply_amounts(draft, amounts)
        if error is not None:
            self.invalid(text, row.page, error[0], error[1], row_bbox)
            self.current = None
            return

        self.drafts.append(draft)
        if len(self.drafts) > self.limits.max_transactions:
            raise BankStatementError(
                "troppi_movimenti",
                f"Il documento contiene troppi movimenti (massimo {self.limits.max_transactions}). "
                "Dividilo in più file.",
            )
        self.current = draft

    def process_undated_row(self, row, dates, amounts, description, text, median_height) -> None:
        layout = self.layout
        assert layout is not None
        if dates:
            self.invalid(
                text, row.page, "data_contabile_mancante",
                "La riga ha una data valuta ma manca la data contabile.", row.bbox,
            )
            self.current = None
            return

        movement_amounts = [item for item in amounts if item[2].kind != "balance"]
        balance_amounts = [item for item in amounts if item[2].kind == "balance"]
        current = self.current

        nearby = (
            current is not None
            and current.page == row.page
            and 0 < row.y - current.last_row_y
            <= CONTINUATION_MAX_GAP_RATIO * median_height
        )

        if movement_amounts:
            # Un importo isolato completa il movimento precedente; con testo
            # proprio sarebbe una riga diversa e non va abbinata a caso.
            if nearby and current.amount is None and not description:
                error = self.apply_amounts(current, amounts)
                current.texts.append(text)
                current.bbox = self.extend_bbox(current.bbox, row)
                current.last_row_y = row.y
                if error is not None:
                    self.drop_current(error[0], error[1])
                else:
                    current.flags.append(
                        FieldIssue(
                            "amount",
                            "importo_su_riga_successiva",
                            "Verificare l'importo associato dalla riga successiva.",
                            REVIEW,
                        )
                    )
                return
            self.invalid(
                text, row.page, "data_mancante",
                "La riga contiene un importo ma non una data riconoscibile.", row.bbox,
            )
            self.current = None
            return

        if balance_amounts:
            if (
                nearby
                and not description
                and current.running_balance is None
                and len(balance_amounts) == 1
            ):
                token = balance_amounts[0][1]
                if token.error is None and not token.ambiguous:
                    current.running_balance = token.signed
                    current.texts.append(text)
                    current.bbox = self.extend_bbox(current.bbox, row)
                    current.last_row_y = row.y
                    current.flags.append(
                        FieldIssue(
                            "running_balance",
                            "saldo_su_riga_successiva",
                            "Verificare il saldo associato dalla riga successiva.",
                            REVIEW,
                        )
                    )
                    return

            self.invalid(
                text, row.page, "saldo_non_associabile",
                "Il saldo non può essere associato con certezza a un movimento.",
                row.bbox,
            )
            self.current = None
            return

        if not description or current is None:
            return

        first_x = min(word.x0 for word in row.words)
        if (
            first_x < layout.description_left - 8
            or row.y - current.last_row_y > CONTINUATION_MAX_GAP_RATIO * median_height
        ):
            return

        current.description_parts.extend(description)
        current.texts.append(text)
        current.bbox = self.extend_bbox(current.bbox, row)
        current.last_row_y = row.y
        if not any(flag.code == "descrizione_su_piu_righe" for flag in current.flags):
            current.flags.append(
                FieldIssue(
                    "description",
                    "descrizione_su_piu_righe",
                    "La descrizione era distribuita su più righe ed è stata unita.",
                    INFO,
                )
            )

    @staticmethod
    def extend_bbox(bbox: list[float], row: Row) -> list[float]:
        x0, y0, x1, y1 = row.bbox
        return [min(bbox[0], x0), min(bbox[1], y0), max(bbox[2], x1), max(bbox[3], y1)]

    def drop_current(self, code: str, message: str) -> None:
        draft = self.current
        if draft is None:
            return
        self.drafts.remove(draft)
        self.invalid(" ".join(draft.texts), draft.page, code, message, draft.bbox)
        self.current = None

    def apply_amounts(self, draft: _Draft, amounts) -> tuple[str, str] | None:
        """Assegna importo e saldo progressivo alla bozza. Restituisce (codice, messaggio) se non valido."""
        movement = [item for item in amounts if item[2].kind != "balance"]
        balance = [item for item in amounts if item[2].kind == "balance"]

        for _word, token, _column, _uncertain in amounts:
            if token.error is not None:
                return "importo_non_valido", "Nella riga c'è un importo non valido."

        if balance and draft.running_balance is None:
            draft.running_balance = balance[0][1].signed
            if len(balance) > 1:
                draft.running_balance = None
                draft.flags.append(
                    FieldIssue("balance", "saldo_riga_multiplo", "Nella riga ci sono più saldi: il saldo progressivo è stato ignorato.", INFO)
                )

        if not movement:
            return None
        if draft.amount is not None:
            return "importi_multipli", "La riga contiene più importi."

        by_kind: dict[str, list] = {}
        for item in movement:
            by_kind.setdefault(item[2].kind, []).append(item)
        if any(len(items) > 1 for items in by_kind.values()):
            return "importi_multipli", "La riga contiene più importi nella stessa colonna."
        if "debit" in by_kind and "credit" in by_kind:
            return "dare_e_avere", "La riga ha un importo sia in dare sia in avere."

        _word, token, column, uncertain = movement[0]
        value = token.value
        assert value is not None
        if column.kind == "debit":
            amount = -value
            if token.explicit_sign == "-":
                draft.flags.append(
                    FieldIssue("amount", "segno_incoerente", "L'importo in dare riporta anche un segno: verifica se è un'uscita o un'entrata.")
                )
        elif column.kind == "credit":
            amount = value
            if token.explicit_sign == "-":
                draft.flags.append(
                    FieldIssue("amount", "segno_incoerente", "L'importo in avere riporta un segno negativo: verifica se è un'uscita o un'entrata.")
                )
        else:
            amount = token.signed
        draft.amount = amount
        draft.unsigned_amount = (
            column.kind == "amount"
            and token.explicit_sign is None
            and amount != 0
        )

        if token.ambiguous:
            draft.flags.append(
                FieldIssue("amount", "importo_ambiguo", "Il formato dell'importo è ambiguo (migliaia o decimali): verifica la cifra.")
            )
        if token.integer_only:
            draft.flags.append(
                FieldIssue("amount", "importo_senza_decimali", "L'importo non ha decimali: verifica la cifra.")
            )
        if uncertain:
            draft.flags.append(
                FieldIssue("amount", "colonna_incerta", "Non è chiaro se l'importo sia in dare o in avere: verifica la colonna.")
            )
        return None

    # -- chiusura ------------------------------------------------------------ #

    def finish(self, page_count: int) -> StatementParseResult:
        transactions = self.build_transactions()
        self.flag_identical(transactions)
        balances = StatementBalances(
            opening=self.pick_balance(self.opening, "iniziale"),
            closing=self.pick_balance(self.closing, "finale", last=True),
            period_start=self.period[0] if self.period else None,
            period_end=self.period[1] if self.period else None,
            total_debits=self.pick_total(self.total_debits, "dare"),
            total_credits=self.pick_total(self.total_credits, "avere"),
        )
        check = self.check_balances(transactions, balances)
        check = self.check_running_balances(transactions, check)
        self.flag_unverified_signs(transactions, check)

        layout_recognized = self.layout_ever
        if not layout_recognized and not self.ocr_pages:
            self.warn(
                "layout_non_riconosciuto",
                "Non siamo riusciti a riconoscere la struttura dei movimenti di questo documento.",
            )

        if page_count and len(self.ocr_pages) == page_count:
            completeness = REQUIRES_OCR
        elif not layout_recognized:
            completeness = UNRECOGNIZED
        elif (
            self.ocr_pages
            or self.invalid_rows
            or self.uninterpreted_pages
            or check.status == BALANCE_MISMATCH
            or check.totals_status == BALANCE_MISMATCH
            or check.running_balance_status == BALANCE_MISMATCH
            or any(
                warning.code in {
                    "saldo_non_leggibile",
                    "saldo_iniziale_multiplo",
                    "saldo_finale_multiplo",
                    "totale_non_leggibile",
                    "totali_contrastanti",
                }
                for warning in self.warnings
            )
        ):
            completeness = PARTIAL
        else:
            completeness = COMPLETE

        if self.ocr_pages:
            self.warn(
                "pagine_da_leggere_con_ocr",
                "Alcune pagine contengono immagini o testo insufficiente e richiedono la lettura OCR.",
            )

        return StatementParseResult(
            layout_recognized=layout_recognized,
            page_count=page_count,
            transactions=transactions,
            invalid_rows=self.invalid_rows,
            warnings=self.warnings,
            balances=balances,
            balance_check=check,
            ocr_pages=tuple(self.ocr_pages),
            completeness=completeness,
        )

    def pick_total(self, values: list[Decimal], label: str) -> Decimal | None:
        if not values:
            return None

        if len(set(values)) > 1:
            self.warn(
                "totali_contrastanti",
                f"Nel documento sono presenti totali {label} diversi: "
                "verificare i valori originali.",
            )
            return None

        return values[0]

    def pick_balance(self, values: list[Decimal], label: str, last: bool = False) -> Decimal | None:
        if not values:
            return None
        if len(set(values)) > 1:
            self.warn(
                f"saldo_{label}_multiplo",
                f"Nel documento ci sono più saldi {label} con valori diversi: verificali.",
            )
            return None
        return values[-1] if last else values[0]

    # -- date ---------------------------------------------------------------- #

    def date_order(self) -> tuple[str, bool]:
        day_first = month_first = False
        for draft in self.drafts:
            for raw in (draft.raw_date, draft.raw_value):
                if raw is None or raw.kind == "iso":
                    continue
                if raw.first > 12 and raw.second <= 12:
                    day_first = True
                elif raw.second > 12 and raw.first <= 12:
                    month_first = True
        mixed = month_first
        if mixed:
            self.warn(
                "formato_data_ambiguo",
                "Le date del documento non seguono con certezza il formato giorno/mese/anno: "
                "verifica le date indicate.",
            )
        return ("month_first" if month_first and not day_first else "day_first"), mixed

    def resolve_date(self, raw: RawDate, order: str) -> tuple[dt.date | None, list[tuple[str, str, str]]]:
        """Restituisce (data, [(codice, messaggio, gravità)]). data None se non valida."""
        notes: list[tuple[str, str, str]] = []
        if raw.kind == "iso":
            year, month, day = raw.first, raw.second, raw.third
        else:
            if raw.first > 12 and raw.second <= 12:
                day, month = raw.first, raw.second
            elif raw.second > 12 and raw.first <= 12:
                day, month = raw.second, raw.first
            elif order == "month_first":
                day, month = raw.second, raw.first
            else:
                day, month = raw.first, raw.second
            year = raw.third
            if raw.kind == "dmy2":
                year = 2000 + raw.third
                notes.append(("anno_a_due_cifre", "L'anno ha due cifre ed è stato letto come 20xx.", INFO))
            elif raw.kind == "dm":
                year = self.infer_year(day, month)
                if year is None:
                    return None, [("anno_mancante", "La data non indica l'anno e non è deducibile dal periodo.", REVIEW)]
                notes.append(("anno_dedotto", "L'anno non era indicato ed è stato dedotto dal periodo del documento.", INFO))
        try:
            value = dt.date(year, month, day)
        except (ValueError, TypeError):
            return None, [("data_non_valida", "La data non è valida.", REVIEW)]
        if not YEAR_RANGE[0] <= value.year <= YEAR_RANGE[1]:
            return None, [("data_non_valida", "La data non è valida.", REVIEW)]
        return value, notes

    def infer_year(self, day: int, month: int) -> int | None:
        if self.period is None:
            return None
        start, end = self.period
        candidates = []
        for year in {start.year, end.year}:
            try:
                value = dt.date(year, month, day)
            except ValueError:
                continue
            if start <= value <= end:
                candidates.append(year)
        return candidates[0] if len(candidates) == 1 else None

    def build_transactions(self) -> list[ParsedTransaction]:
        order, mixed_evidence = self.date_order()
        transactions: list[ParsedTransaction] = []
        for draft in self.drafts:
            text = " ".join(draft.texts)
            booking, notes = self.resolve_date(draft.raw_date, order)
            if booking is None:
                self.invalid(text, draft.page, notes[0][0], notes[0][1], draft.bbox)
                continue
            if draft.amount is None:
                self.invalid(text, draft.page, "importo_mancante", "Non è stato trovato l'importo del movimento.", draft.bbox)
                continue

            flags = list(draft.flags)
            flags.extend(FieldIssue("date", code, message, severity) for code, message, severity in notes)
            if mixed_evidence and draft.raw_date.kind != "iso":
                first, second = draft.raw_date.first, draft.raw_date.second
                if first <= 12 and second <= 12 and first != second:
                    flags.append(FieldIssue("date", "data_ambigua", "La data può essere letta in due modi (giorno/mese): verificala."))

            value_date = None
            if draft.raw_value is not None:
                value_date, value_notes = self.resolve_date(draft.raw_value, order)
                if value_date is None:
                    flags.append(FieldIssue("value_date", "data_valuta_non_valida", "La data valuta non è valida e non è stata usata."))
                else:
                    flags.extend(FieldIssue("value_date", code, message, severity) for code, message, severity in value_notes)
                    if mixed_evidence and draft.raw_value.kind != "iso":
                        first = draft.raw_value.first
                        second = draft.raw_value.second

                        if first <= 12 and second <= 12 and first != second:
                            flags.append(
                                FieldIssue(
                                    "value_date",
                                    "data_valuta_ambigua",
                                    "La data valuta può essere letta in due modi: "
                                    "verifica giorno e mese.",
                                )
                            )


            if self.period and not (self.period[0] <= booking <= self.period[1]):
                flags.append(FieldIssue("date", "data_fuori_periodo", "La data è fuori dal periodo indicato nel documento."))

            description = clean_text(" ".join(draft.description_parts))
            if not description:
                flags.append(FieldIssue("description", "descrizione_mancante", "La descrizione del movimento non è stata trovata."))

            transactions.append(
                ParsedTransaction(
                    page=draft.page,
                    booking_date=booking,
                    value_date=value_date,
                    description=description,
                    amount=draft.amount,
                    running_balance=draft.running_balance,
                    bbox=tuple(draft.bbox),
                    flags=flags,
                    unsigned_amount=draft.unsigned_amount,
                )
            )
        return transactions

    # -- controlli sull'insieme ------------------------------------------------ #

    def flag_identical(self, transactions: list[ParsedTransaction]) -> None:
        groups: dict[tuple, list[ParsedTransaction]] = {}
        for transaction in transactions:
            key = (transaction.booking_date, _normalize(transaction.description), transaction.amount)
            groups.setdefault(key, []).append(transaction)
        identical = [group for group in groups.values() if len(group) > 1]
        for group in identical:
            for transaction in group:
                transaction.flags.append(
                    FieldIssue(
                        "row",
                        "movimento_identico",
                        "Nel documento ci sono movimenti identici: possono essere legittimi, verifica che non siano un doppione.",
                    )
                )
        if identical:
            self.warn(
                "movimenti_identici",
                f"Ci sono {len(identical)} gruppi di movimenti identici: sono stati mantenuti tutti.",
                severity=INFO,
            )

    def check_balances(self, transactions: list[ParsedTransaction], balances: StatementBalances) -> BalanceCheck:
        actual = sum((item.amount for item in transactions), Decimal("0.00"))
        credits = sum((item.amount for item in transactions if item.amount > 0), Decimal("0.00"))
        debits = -sum((item.amount for item in transactions if item.amount < 0), Decimal("0.00"))

        totals_status = BALANCE_NOT_AVAILABLE
        if balances.total_debits is not None or balances.total_credits is not None:
            matches = (
                balances.total_debits is None or balances.total_debits == debits
            ) and (balances.total_credits is None or balances.total_credits == credits)
            totals_status = BALANCE_OK if matches else BALANCE_MISMATCH
            if not matches:
                self.warn(
                    "totali_non_coincidenti",
                    "I totali dare/avere indicati nel documento non coincidono con i movimenti letti.",
                )

        if balances.opening is None or balances.closing is None:
            if balances.opening is not None or balances.closing is not None:
                self.warn(
                    "saldo_parziale",
                    "È stato trovato solo uno tra saldo iniziale e finale: la quadratura non è verificabile.",
                    severity=INFO,
                )
            elif transactions:
                self.warn(
                    "quadratura_non_verificabile",
                    "Nel documento non sono stati trovati i saldi: la quadratura non è verificabile.",
                    severity=INFO,
                )
            return BalanceCheck(
                actual=actual if transactions else None, totals_status=totals_status
            )

        expected = balances.closing - balances.opening
        if actual == expected:
            return BalanceCheck(
                status=BALANCE_OK, expected=expected, actual=actual,
                difference=Decimal("0.00"), totals_status=totals_status,
            )

        inverted = (
            self.layout_uses_debit_credit() and -actual == expected and actual != Decimal("0.00")
        )
        self.warn(
            "quadratura_non_corretta",
            "Il saldo iniziale più i movimenti letti non corrisponde al saldo finale: "
            "potrebbero mancare movimenti o esserci errori di lettura.",
        )
        if inverted:
            self.warn(
                "possibile_inversione_dare_avere",
                "La quadratura torna invertendo dare e avere: verifica il segno dei movimenti.",
            )
        return BalanceCheck(
            status=BALANCE_MISMATCH, expected=expected, actual=actual,
            difference=actual - expected, debit_credit_inversion_suspected=inverted,
            totals_status=totals_status,
        )

    def layout_uses_debit_credit(self) -> bool:
        return not self.single_amount_layout

    def check_running_balances(self, transactions: list[ParsedTransaction], check: BalanceCheck) -> BalanceCheck:
        pairs = [
            (first, second)
            for first, second in zip(transactions, transactions[1:])
            if first.running_balance is not None and second.running_balance is not None
        ]
        if not pairs:
            return check

        forward = [second.running_balance - first.running_balance == second.amount for first, second in pairs]
        backward = [first.running_balance - second.running_balance == first.amount for first, second in pairs]
        if all(forward) or all(backward):
            status = BALANCE_OK
        else:
            status = BALANCE_MISMATCH
            use_forward = sum(forward) >= sum(backward)
            matches = forward if use_forward else backward
            if any(matches):
                for (first, second), matched in zip(pairs, matches):
                    if not matched:
                        (second if use_forward else first).flags.append(
                            FieldIssue("amount", "saldo_progressivo_non_coerente", "Il saldo progressivo non torna con l'importo: verifica importo e segno.")
                        )
            self.warn(
                "saldo_progressivo_non_coerente",
                "Il saldo progressivo indicato nel documento non è coerente con i movimenti letti.",
            )
        return replace(check, running_balance_status=status)

    def flag_unverified_signs(self, transactions: list[ParsedTransaction], check: BalanceCheck) -> None:
        if (
            check.status == BALANCE_OK
            and check.running_balance_status != BALANCE_MISMATCH
            and check.totals_status != BALANCE_MISMATCH
            and not self.invalid_rows
            and not self.ocr_pages
            and not self.uninterpreted_pages
            and not any(w.severity != INFO for w in self.warnings)
        ):
            return

        unsigned = [
            transaction for transaction in transactions
            if transaction.unsigned_amount
        ]

        if not unsigned:
            return

        for transaction in unsigned:
            transaction.flags.append(
                FieldIssue(
                    "amount",
                    "segno_non_verificabile",
                    "L'importo non ha un segno esplicito: "
                    "verifica se rappresenta un'entrata o un'uscita.",
                )
            )

        self.warn(
            "segno_non_verificabile",
            "Alcuni importi non hanno un segno verificabile.",
        )



def parse_statement(
    pages: Sequence[PageContent], limits: StatementLimits | None = None
) -> StatementParseResult:
    """Interpreta i movimenti di un estratto conto a partire dalle pagine con parole e coordinate."""
    parser = _Parser(limits or get_default_limits())
    for page in pages:
        parser.feed_page(page)
    return parser.finish(len(pages))
