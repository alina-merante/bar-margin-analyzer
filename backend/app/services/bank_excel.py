"""Read bank movements from structured Excel files (.xlsx via openpyxl, .xls via xlrd).

Nothing in the workbook is executed: formulas are never evaluated (only the value
cached by the application that saved the file is read), macros are not loaded and
external links are ignored.
"""

import datetime as dt
import math
import zipfile
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from io import BytesIO

import xlrd
from openpyxl import load_workbook

MAX_EXCEL_BYTES = 5 * 1024 * 1024
MAX_DATA_ROWS = 5000
MAX_SCANNED_ROWS = 20000
MAX_COLUMNS = 50
MAX_ZIP_ENTRIES = 200
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_ABSOLUTE_AMOUNT = Decimal(10) ** 10
REQUIRED_HEADERS = ("date", "description", "amount")
EXCEL_EXTENSIONS = ("xlsx", "xls")

_CENT = Decimal("0.01")
_FLOAT_NOISE = Decimal("0.000001")

# Each cell is normalised to (kind, value) so both formats share the same rules.
_EMPTY = ("empty", None)
EMPTY_CELL = _EMPTY
_FORMULA_WITHOUT_VALUE = ("formula_without_value", None)


class BankExcelError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def parse_bank_excel(extension: str, content: bytes) -> list[tuple[dt.date, str, Decimal]]:
    return _rows_from_grid(read_excel_grid(extension, content))


def read_excel_grid(extension: str, content: bytes) -> list[list[tuple]]:
    extension = extension.lower().lstrip(".")
    if extension not in EXCEL_EXTENSIONS:
        raise BankExcelError("Unsupported Excel format")
    if not content:
        raise BankExcelError("Excel file is empty")
    if len(content) > MAX_EXCEL_BYTES:
        raise BankExcelError(
            f"Excel file exceeds the {MAX_EXCEL_BYTES // (1024 * 1024)} MB limit",
            status_code=413,
        )

    try:
        sheets = _read_xlsx(content) if extension == "xlsx" else _read_xls(content)
    except BankExcelError:
        raise
    except Exception as exc:
        raise BankExcelError(
            f"Excel file is corrupted or is not a valid .{extension} file"
        ) from exc

    if len(sheets) > 1:
        raise BankExcelError("Excel file must contain a single sheet with data")
    if not sheets:
        raise BankExcelError("Excel file does not contain any data")
    return sheets[0]


def _check_xlsx_container(content: bytes) -> None:
    with zipfile.ZipFile(BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ZIP_ENTRIES:
            raise BankExcelError("Excel file has an unsupported structure")
        if sum(entry.file_size for entry in entries) > MAX_ZIP_UNCOMPRESSED_BYTES:
            raise BankExcelError("Excel file content is too large")


def _read_xlsx(content: bytes) -> list[list[list[tuple]]]:
    _check_xlsx_container(content)
    values_book = load_workbook(
        BytesIO(content), read_only=True, data_only=True, keep_links=False
    )
    try:
        formulas_book = load_workbook(
            BytesIO(content), read_only=True, data_only=False, keep_links=False
        )
        try:
            sheets = []
            for values_sheet, formulas_sheet in zip(
                values_book.worksheets, formulas_book.worksheets
            ):
                grid = _xlsx_grid(values_sheet, formulas_sheet)
                if grid:
                    sheets.append(grid)
            return sheets
        finally:
            formulas_book.close()
    finally:
        values_book.close()


def _xlsx_grid(values_sheet, formulas_sheet) -> list[list[tuple]]:
    grid: list[list[tuple]] = []
    last_filled = 0
    rows = zip(
        values_sheet.iter_rows(max_col=MAX_COLUMNS),
        formulas_sheet.iter_rows(max_col=MAX_COLUMNS),
    )
    for index, (value_row, formula_row) in enumerate(rows, start=1):
        if index > MAX_SCANNED_ROWS:
            raise BankExcelError(f"Excel sheet has more than {MAX_SCANNED_ROWS} rows")
        row = [
            _xlsx_cell(value_cell, formula_cell)
            for value_cell, formula_cell in zip(value_row, formula_row)
        ]
        grid.append(row)
        if any(cell != _EMPTY for cell in row):
            last_filled = index
    return grid[:last_filled]


def _xlsx_cell(value_cell, formula_cell) -> tuple:
    value = getattr(value_cell, "value", None)
    if getattr(value_cell, "data_type", None) == "e":
        return ("error", value)
    if value is None:
        if getattr(formula_cell, "data_type", None) == "f":
            return _FORMULA_WITHOUT_VALUE
        return _EMPTY
    if isinstance(value, bool):
        return ("other", value)
    if isinstance(value, dt.datetime):
        return ("date", value.date())
    if isinstance(value, dt.date):
        return ("date", value)
    if isinstance(value, (int, float)):
        return ("number", value)
    if isinstance(value, str):
        return ("text", value) if value.strip() else _EMPTY
    return ("other", value)


def _read_xls(content: bytes) -> list[list[list[tuple]]]:
    book = xlrd.open_workbook(file_contents=content, formatting_info=False)
    try:
        sheets = []
        for sheet in book.sheets():
            if sheet.nrows > MAX_SCANNED_ROWS:
                raise BankExcelError(f"Excel sheet has more than {MAX_SCANNED_ROWS} rows")
            grid = []
            last_filled = 0
            for row_index in range(sheet.nrows):
                row = [
                    _xls_cell(sheet.cell(row_index, col_index), book.datemode)
                    for col_index in range(min(sheet.ncols, MAX_COLUMNS))
                ]
                grid.append(row)
                if any(cell != _EMPTY for cell in row):
                    last_filled = row_index + 1
            grid = grid[:last_filled]
            if grid:
                sheets.append(grid)
        return sheets
    finally:
        book.release_resources()


def _xls_cell(cell, datemode: int) -> tuple:
    kind = cell.ctype
    if kind in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return _EMPTY
    if kind == xlrd.XL_CELL_TEXT:
        return ("text", cell.value) if cell.value.strip() else _EMPTY
    if kind == xlrd.XL_CELL_NUMBER:
        return ("number", cell.value)
    if kind == xlrd.XL_CELL_DATE:
        # Values below 1 are times without a date.
        if cell.value < 1:
            return ("other", cell.value)
        try:
            return ("date", xlrd.xldate.xldate_as_datetime(cell.value, datemode).date())
        except (xlrd.xldate.XLDateError, OverflowError, ValueError):
            return ("other", cell.value)
    if kind == xlrd.XL_CELL_ERROR:
        return ("error", cell.value)
    return ("other", cell.value)


def _rows_from_grid(grid: list[list[tuple]]) -> list[tuple[dt.date, str, Decimal]]:
    header_index = next(
        index for index, row in enumerate(grid) if any(cell != _EMPTY for cell in row)
    )
    columns: dict[str, int] = {}
    for position, (kind, value) in enumerate(grid[header_index]):
        if kind != "text":
            continue
        name = value.strip().lower()
        if name in REQUIRED_HEADERS:
            if name in columns:
                raise BankExcelError(f"Excel header {name} is duplicated")
            columns[name] = position
    if len(columns) != len(REQUIRED_HEADERS):
        raise BankExcelError(
            "Excel file must contain required headers: date, description, amount"
        )

    rows = []
    for index in range(header_index + 1, len(grid)):
        line = index + 1
        cells = {
            name: grid[index][position] if position < len(grid[index]) else _EMPTY
            for name, position in columns.items()
        }
        if all(cell == _EMPTY for cell in cells.values()):
            continue
        if len(rows) >= MAX_DATA_ROWS:
            raise BankExcelError(f"Excel file exceeds {MAX_DATA_ROWS} rows")
        try:
            rows.append(
                (
                    _to_date(cells["date"]),
                    _to_description(cells["description"]),
                    _to_amount(cells["amount"]),
                )
            )
        except ValueError as exc:
            raise BankExcelError(f"Invalid row at line {line}: {exc}") from exc
    return rows


def _reject_unreliable(cell: tuple, label: str) -> None:
    kind, _value = cell
    if kind == "formula_without_value":
        raise ValueError(f"{label} is a formula without a stored value")
    if kind == "error":
        raise ValueError(f"{label} contains an Excel error")
    if kind == "empty":
        raise ValueError(f"{label} is required")


def _to_date(cell: tuple) -> dt.date:
    _reject_unreliable(cell, "date")
    kind, value = cell
    if kind == "date":
        return value
    if kind == "text":
        try:
            return dt.date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError("date must be an Excel date or YYYY-MM-DD text")


def _to_description(cell: tuple) -> str:
    _reject_unreliable(cell, "description")
    kind, value = cell
    if kind != "text":
        raise ValueError("description must be text")
    return value.strip()


def _to_amount(cell: tuple) -> Decimal:
    _reject_unreliable(cell, "amount")
    kind, value = cell
    if kind == "number":
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("amount must be a finite number")
            exact = Decimal(repr(value))
            tolerance = _FLOAT_NOISE
        else:
            exact = Decimal(value)
            tolerance = Decimal(0)
    elif kind == "text":
        try:
            exact = Decimal(value.strip())
        except InvalidOperation as exc:
            raise ValueError("amount is not a valid number") from exc
        tolerance = Decimal(0)
    else:
        raise ValueError("amount must be a number")

    if not exact.is_finite():
        raise ValueError("amount must be a finite number")
    try:
        amount = exact.quantize(_CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("amount is out of range") from exc
    if abs(amount - exact) > tolerance:
        raise ValueError("amount must have at most two decimal places")
    if abs(amount) >= MAX_ABSOLUTE_AMOUNT:
        raise ValueError("amount is out of range")
    return amount
