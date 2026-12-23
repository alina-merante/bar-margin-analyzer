"""Parser generico delle vendite per prodotto da CSV, XLS e XLSX.

Indipendente dalla marca del registratore di cassa: le colonne sono riconosciute
da intestazioni italiane o inglesi oppure assegnate manualmente. Le anomalie non
vengono corrette né le righe scartate: restano sulla riga per la revisione.
"""

from __future__ import annotations

import csv
import datetime as dt
import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from io import StringIO

from app.services import bank_excel

SUPPORTED_EXTENSIONS = ("csv", *bank_excel.EXCEL_EXTENSIONS)
MAX_ABSOLUTE_VALUE = Decimal(10) ** 10
QUANTITY_DECIMALS = 3
TOTAL_DECIMALS = 2
_FLOAT_NOISE = Decimal("0.000001")
DATE_ORDERS = ("dmy", "mdy")
_CSV_DELIMITERS = (";", ",", "\t", "|")

FIELD_LABELS = {
    "product": "prodotto",
    "quantity": "quantità",
    "total": "totale",
    "plu": "codice PLU",
    "category": "categoria",
    "date": "data",
    "period_start": "inizio periodo",
    "period_end": "fine periodo",
}
# Il totale è opzionale: se manca o è vuoto resta NULL, mai zero.
REQUIRED_FIELDS = ("product", "quantity")
FIELDS = tuple(FIELD_LABELS)

_RAW_HEADER_ALIASES = {
    "product": {"prodotto", "articolo", "product", "item", "nome prodotto", "nome articolo", "product name"},
    "quantity": {"quantita", "qta", "qty", "quantity", "pezzi", "n pezzi"},
    "total": {"totale", "totale venduto", "importo", "importo totale", "valore", "ricavo", "incasso",
              "total", "total amount", "amount", "revenue"},
    "plu": {"plu", "codice plu", "codice articolo", "codice", "cod", "code", "product code", "item code"},
    "category": {"categoria", "reparto", "gruppo", "category", "department"},
    "date": {"data", "date", "giorno", "day"},
    "period_start": {"dal", "da", "data inizio", "inizio periodo", "periodo inizio", "from", "period start"},
    "period_end": {"al", "a", "data fine", "fine periodo", "periodo fine", "to", "period end"},
}

_ISO_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_DMY_DATE = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})")
_NUMBER_TEXT = re.compile(r"\d+(?:[.,]\d+)*")


class SalesImportError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class SalesRow:
    source_row: int
    product: str | None
    plu: str | None
    category: str | None
    quantity: Decimal | None
    total: Decimal | None
    sale_date: dt.date | None
    period_start: dt.date | None
    period_end: dt.date | None
    issues: tuple[str, ...]
    raw: tuple[object, ...] = ()
    source_page: int | None = None

    @property
    def needs_review(self) -> bool:
        return bool(self.issues)


@dataclass(frozen=True)
class RawLine:
    source_row: int
    values: tuple[object, ...]


@dataclass(frozen=True)
class _Line:
    source_row: int
    cells: tuple[tuple, ...]
    raw: tuple[object, ...]


@dataclass(frozen=True)
class SalesParseResult:
    file_format: str
    header_row: int
    columns: dict[str, int]
    rows: tuple[SalesRow, ...]
    header: tuple[object, ...] = ()
    preamble: tuple[RawLine, ...] = ()

    @property
    def review_rows(self) -> tuple[SalesRow, ...]:
        return tuple(row for row in self.rows if row.needs_review)


def _normalize_header(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.sub(r"[\s_\-/.]+", " ", plain.lower()).split())


HEADER_ALIASES = {
    field: frozenset(_normalize_header(alias) for alias in aliases)
    for field, aliases in _RAW_HEADER_ALIASES.items()
}


def parse_sales_file(
    filename: str,
    content: bytes,
    column_mapping: Mapping[str, int | str] | None = None,
    *,
    header_row: int | None = None,
    date_order: str | None = None,
) -> SalesParseResult:
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in SUPPORTED_EXTENSIONS:
        raise SalesImportError("Formato non supportato: usa CSV, XLS o XLSX")
    if date_order is not None and date_order not in DATE_ORDERS:
        raise SalesImportError("Ordine date non valido: usare dmy o mdy", 422)

    lines = _csv_lines(content) if extension == "csv" else _excel_lines(extension, content)
    header_index = _find_header(lines, header_row)
    header = lines[header_index]
    columns = _map_columns(header.cells, column_mapping)

    data_lines = [line for line in lines[header_index + 1:] if _has_content(line.cells)]
    if not data_lines:
        raise SalesImportError("Il file contiene solo intestazioni, nessuna riga di dati", 422)
    if len(data_lines) > bank_excel.MAX_DATA_ROWS:
        raise SalesImportError(f"Il file supera {bank_excel.MAX_DATA_ROWS} righe")

    width = _header_width(header.cells)
    names = tuple(_header_name(value) for value in header.raw)
    rows = tuple(_build_row(line, columns, width, names, date_order) for line in data_lines)
    preamble = tuple(
        RawLine(line.source_row, line.raw)
        for line in lines[:header_index]
        if _has_content(line.cells)
    )
    return SalesParseResult(
        file_format=extension,
        header_row=header.source_row,
        columns=columns,
        rows=rows,
        header=header.raw,
        preamble=preamble,
    )


def _find_header(lines: list[_Line], header_row: int | None) -> int:
    if header_row is None:
        index = next((i for i, line in enumerate(lines) if _has_content(line.cells)), None)
        if index is None:
            raise SalesImportError("Il file non contiene dati")
        return index
    if isinstance(header_row, bool) or not isinstance(header_row, int) or header_row < 1:
        raise SalesImportError("Numero di riga dell'intestazione non valido", 422)
    index = next((i for i, line in enumerate(lines) if line.source_row == header_row), None)
    if index is None or not _has_content(lines[index].cells):
        raise SalesImportError(f"Riga di intestazione {header_row} non trovata o vuota", 422)
    return index


def _header_width(cells: tuple[tuple, ...]) -> int:
    return max((index + 1 for index, cell in enumerate(cells) if not _is_empty(cell)), default=0)


def _header_name(value: object) -> str:
    return "" if value is None else str(value).strip()


def _has_content(cells: tuple[tuple, ...]) -> bool:
    return any(not _is_empty(cell) for cell in cells)


def _is_empty(cell: tuple) -> bool:
    return cell[0] == "empty"


def _csv_lines(content: bytes) -> list[_Line]:
    if not content:
        raise SalesImportError("Il file è vuoto")
    if len(content) > bank_excel.MAX_EXCEL_BYTES:
        raise SalesImportError("Il file supera il limite di dimensione consentito", 413)

    text = _decode_csv(content)
    reader = csv.reader(StringIO(text), delimiter=_detect_delimiter(text), strict=True)
    lines = []
    try:
        for record in reader:
            cells = tuple(
                ("text", value) if value.strip() else bank_excel.EMPTY_CELL for value in record
            )
            lines.append(_Line(reader.line_num, cells, tuple(record)))
    except csv.Error as exc:
        raise SalesImportError(f"File CSV non valido alla riga {reader.line_num}: {exc}") from exc
    return lines


def _decode_csv(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise SalesImportError("Il file CSV deve essere in UTF-8 o Windows-1252")


def _detect_delimiter(text: str) -> str:
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    best, best_count = ";", 1
    for delimiter in _CSV_DELIMITERS:
        try:
            count = len(next(csv.reader([first_line], delimiter=delimiter)))
        except (csv.Error, StopIteration):
            count = 1
        if count > best_count:
            best, best_count = delimiter, count
    return best


def _excel_lines(extension: str, content: bytes) -> list[_Line]:
    try:
        grid = bank_excel.read_excel_grid(extension, content)
    except bank_excel.BankExcelError as exc:
        raise SalesImportError(str(exc), exc.status_code) from exc
    return [
        _Line(index, tuple(row), tuple(value for _kind, value in row))
        for index, row in enumerate(grid, start=1)
    ]


def _map_columns(
    header_cells: list[tuple],
    column_mapping: Mapping[str, int | str] | None,
) -> dict[str, int]:
    headers = [
        _normalize_header(value) if kind == "text" else ""
        for kind, value in header_cells
    ]
    if column_mapping is None:
        return _detect_columns(headers)
    return _manual_columns(headers, dict(column_mapping))


def _detect_columns(headers: list[str]) -> dict[str, int]:
    found: dict[str, list[int]] = {field: [] for field in FIELDS}
    for index, header in enumerate(headers):
        for field, aliases in HEADER_ALIASES.items():
            if header and header in aliases:
                found[field].append(index)

    missing = [FIELD_LABELS[field] for field in REQUIRED_FIELDS if not found[field]]
    if missing:
        raise SalesImportError(
            "Colonne obbligatorie non riconosciute: " + ", ".join(missing)
            + ". Usa la mappatura manuale delle colonne.",
            422,
        )
    ambiguous = [FIELD_LABELS[field] for field in FIELDS if len(found[field]) > 1]
    if ambiguous:
        raise SalesImportError(
            "Colonne ambigue per: " + ", ".join(ambiguous)
            + ". Usa la mappatura manuale delle colonne.",
            422,
        )
    return {field: indexes[0] for field, indexes in found.items() if indexes}


def _manual_columns(headers: list[str], mapping: dict) -> dict[str, int]:
    unknown = sorted(set(mapping) - set(FIELDS))
    if unknown:
        raise SalesImportError("Campi di mappatura sconosciuti: " + ", ".join(unknown), 422)
    missing = [FIELD_LABELS[field] for field in REQUIRED_FIELDS if field not in mapping]
    if missing:
        raise SalesImportError("Mappatura incompleta, manca: " + ", ".join(missing), 422)

    columns = {
        field: _resolve_column(reference, headers, FIELD_LABELS[field])
        for field, reference in mapping.items()
    }
    if len(set(columns.values())) != len(columns):
        raise SalesImportError("La stessa colonna non può essere assegnata a più campi", 422)
    return columns


def _resolve_column(reference: object, headers: list[str], label: str) -> int:
    if isinstance(reference, bool):
        raise SalesImportError(f"Riferimento colonna non valido per {label}", 422)
    if isinstance(reference, int):
        if 0 <= reference < len(headers):
            return reference
        raise SalesImportError(f"Indice colonna non valido per {label}", 422)
    if isinstance(reference, str):
        key = _normalize_header(reference)
        matches = [index for index, header in enumerate(headers) if header == key]
        if len(matches) == 1:
            return matches[0]
        raise SalesImportError(f"Intestazione non trovata o duplicata per {label}", 422)
    raise SalesImportError(f"Riferimento colonna non valido per {label}", 422)


def _build_row(
    line: _Line,
    columns: dict[str, int],
    header_width: int,
    header_names: tuple[str, ...],
    date_order: str | None,
    required_fields: tuple[str, ...] = REQUIRED_FIELDS,
) -> SalesRow:
    issues: list[str] = []
    cells = line.cells

    def cell(field: str) -> tuple:
        index = columns.get(field)
        if index is None or index >= len(cells):
            return bank_excel.EMPTY_CELL
        return cells[index]

    product = _text(cell("product"), "prodotto", issues)
    plu = _code(cell("plu"), issues)
    category = _text(cell("category"), "categoria", issues)
    quantity = _number(cell("quantity"), "quantità", QUANTITY_DECIMALS, issues)
    total = _number(cell("total"), "totale", TOTAL_DECIMALS, issues)
    sale_date = _date(cell("date"), "data", issues, date_order)
    period_start = _date(cell("period_start"), "inizio periodo", issues, date_order)
    period_end = _date(cell("period_end"), "fine periodo", issues, date_order)

    parsed = {"product": product, "quantity": quantity, "total": total}
    for field in required_fields:
        if parsed[field] is None and _is_empty(cell(field)):
            issues.append(f"{FIELD_LABELS[field]}: campo obbligatorio mancante")

    period_cells_used = not (_is_empty(cell("period_start")) and _is_empty(cell("period_end")))
    if (period_start is None) != (period_end is None) and period_cells_used:
        issues.append("periodo incompleto: indicare inizio e fine")
    elif period_start and period_end:
        if period_start > period_end:
            issues.append("periodo non valido: inizio successivo alla fine")
        elif sale_date and not period_start <= sale_date <= period_end:
            issues.append("data fuori dal periodo indicato")

    # Una riga che termina senza la sola colonna del totale è una cella vuota, non una riga incompleta.
    omitted = range(len(cells), header_width)
    if any(index != columns.get("total") for index in omitted):
        issues.append(f"riga incompleta: {len(cells)} colonne su {header_width}")
    mapped = set(columns.values())
    for index, cell_value in enumerate(cells):
        if not _is_empty(cell_value) and index not in mapped:
            name = header_names[index] if index < len(header_names) else ""
            suffix = f": {name}" if name else ""
            issues.append(f"valore non associato a un campo (colonna {index + 1}{suffix})")

    return SalesRow(
        source_row=line.source_row,
        product=product,
        plu=plu,
        category=category,
        quantity=quantity,
        total=total,
        sale_date=sale_date,
        period_start=period_start,
        period_end=period_end,
        issues=tuple(issues),
        raw=line.raw,
    )


def _kind_issue(label: str, kind: str) -> str:
    if kind == "formula_without_value":
        return f"{label}: formula senza valore memorizzato"
    if kind == "error":
        return f"{label}: errore nella cella"
    return f"{label}: tipo di valore non valido"


def _text(cell: tuple, label: str, issues: list[str]) -> str | None:
    kind, value = cell
    if kind == "empty":
        return None
    if kind == "text":
        return value.strip() or None
    issues.append(_kind_issue(label, kind))
    return None


def _code(cell: tuple, issues: list[str]) -> str | None:
    kind, value = cell
    if kind == "number" and float(value).is_integer():
        return str(int(value))
    return _text(cell, FIELD_LABELS["plu"], issues)


def _number(cell: tuple, label: str, max_decimals: int, issues: list[str]) -> Decimal | None:
    kind, value = cell
    if kind == "empty":
        return None
    try:
        if kind == "number":
            exact = _float_to_decimal(value) if isinstance(value, float) else Decimal(value)
        elif kind == "text":
            exact = _parse_number_text(value)
        else:
            issues.append(_kind_issue(label, kind))
            return None
    except (ValueError, InvalidOperation) as exc:
        issues.append(f"{label}: {exc}")
        return None

    if abs(exact) >= MAX_ABSOLUTE_VALUE:
        issues.append(f"{label}: valore fuori dai limiti")
        return None
    places = max(0, -exact.normalize().as_tuple().exponent)
    if places > max_decimals:
        rounded = exact.quantize(Decimal(1).scaleb(-max_decimals), rounding=ROUND_HALF_UP)
        # Binary float noise only (e.g. 0.1 + 0.2); other excess decimals are not rounded.
        if kind == "number" and isinstance(value, float) and abs(rounded - exact) <= _FLOAT_NOISE:
            return rounded
        issues.append(f"{label}: più di {max_decimals} decimali")
        return None
    return exact


def _float_to_decimal(value: float) -> Decimal:
    if not math.isfinite(value):
        raise ValueError("numero non finito")
    return Decimal(repr(value))


def _parse_number_text(raw: str) -> Decimal:
    text = raw.strip().strip("€").strip()
    if not text:
        raise ValueError("numero non valido")
    if any(char.isspace() for char in text):
        raise ValueError("spazi interni non ammessi")
    sign = ""
    if text[0] in ("+", "-"):
        sign, text = text[0], text[1:]
    if not _NUMBER_TEXT.fullmatch(text):
        raise ValueError("numero non valido")

    separators = {char for char in text if char in ".,"}
    if len(separators) == 2:
        decimal_at = max(text.rfind("."), text.rfind(","))
        thousands = "." if text[decimal_at] == "," else ","
        integer_part, fraction = text[:decimal_at], text[decimal_at + 1:]
        if not _is_thousands_grouped(integer_part, thousands):
            raise ValueError("separatori delle migliaia non validi")
        normalized = integer_part.replace(thousands, "") + "." + fraction
    elif len(separators) == 1:
        separator = separators.pop()
        parts = text.split(separator)
        if len(parts) > 2:
            if not _is_thousands_grouped(text, separator):
                raise ValueError("separatori delle migliaia non validi")
            normalized = text.replace(separator, "")
        else:
            integer_part, fraction = parts
            if len(fraction) == 3 and len(integer_part) <= 3:
                raise ValueError("formato ambiguo: possibili migliaia o decimali")
            normalized = f"{integer_part}.{fraction}"
    else:
        normalized = text
    return Decimal(f"{sign}{normalized}")


def _is_thousands_grouped(text: str, separator: str) -> bool:
    return re.fullmatch(rf"\d{{1,3}}(?:{re.escape(separator)}\d{{3}})+", text) is not None


def _date(cell: tuple, label: str, issues: list[str], date_order: str | None) -> dt.date | None:
    kind, value = cell
    if kind == "empty":
        return None
    if kind == "date":
        return value
    if kind == "text":
        try:
            return _parse_date_text(value.strip(), date_order)
        except ValueError as exc:
            issues.append(f"{label}: {exc}")
            return None
    issues.append(_kind_issue(label, kind))
    return None


def _parse_date_text(text: str, date_order: str | None) -> dt.date:
    iso = _ISO_DATE.fullmatch(text)
    if iso:
        return _make_date(int(iso[1]), int(iso[2]), int(iso[3]))
    slash = _DMY_DATE.fullmatch(text)
    if not slash:
        raise ValueError("formato non riconosciuto (usare AAAA-MM-GG o GG/MM/AAAA)")
    first, second, year = int(slash[1]), int(slash[2]), int(slash[3])
    if date_order == "dmy":
        return _make_date(year, second, first)
    if date_order == "mdy":
        return _make_date(year, first, second)
    if first == second:
        return _make_date(year, first, first)
    if first > 12 >= second:
        return _make_date(year, second, first)
    if second > 12 >= first:
        return _make_date(year, first, second)
    if first <= 12 and second <= 12:
        raise ValueError("formato ambiguo: indicare l'ordine GG/MM o MM/GG")
    raise ValueError("data non valida")


def _make_date(year: int, month: int, day: int) -> dt.date:
    try:
        return dt.date(year, month, day)
    except ValueError as exc:
        raise ValueError("data non valida") from exc
