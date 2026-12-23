"""Conversione dei file PLU caricati in contenuto per le bozze di importazione.

Il modulo non accede al database. Trasforma il risultato dei parser in valori
pronti per `SalesImportDraft` e `SalesImportDraftRow` senza correggere i valori
numerici, senza dedurre date o ricavi e senza eliminare righe identiche.
"""

from dataclasses import dataclass
from typing import Any

from app.services import bank_excel
from app.services.bank_statement_common import StatementLimits
from app.services.sales_import import SalesImportError, SalesRow, parse_sales_file
from app.services.sales_pdf_import import (
    FOOTER_REASON,
    OCR_IMAGE_EXTENSIONS,
    STATUS_OCR_REQUIRED,
    STATUS_PARSED,
    STATUS_PARTIAL,
    STATUS_REVIEW_REQUIRED,
    SUMMARY_REASON,
    ReportLine,
    parse_sales_document,
)

TABULAR_EXTENSIONS = ("csv", *bank_excel.EXCEL_EXTENSIONS)
DOCUMENT_EXTENSIONS = ("pdf", *OCR_IMAGE_EXTENSIONS)
SUPPORTED_EXTENSIONS = (*TABULAR_EXTENSIONS, *DOCUMENT_EXTENSIONS)

PDF_SIGNATURE_WINDOW = 1024
_SIGNATURES = {
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "xlsx": (b"PK\x03\x04",),
    "xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
}

# Valori di colonna della tabella `sales_import_draft_rows`.
PLU_CODE_MAX_LENGTH = 32
PRODUCT_NAME_MAX_LENGTH = 255

EXTRACTION_STATUS_BY_RESULT = {
    STATUS_PARSED: "complete",
    STATUS_PARTIAL: "partial",
    STATUS_REVIEW_REQUIRED: "review_required",
    STATUS_OCR_REQUIRED: "ocr_required",
}
INFORMATIVE_REASONS = (FOOTER_REASON, SUMMARY_REASON)


@dataclass(frozen=True)
class PreparedDraft:
    extraction_method: str
    extraction_status: str
    metadata: dict[str, Any]
    rows: tuple[dict[str, Any], ...]


def extension_of(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def max_upload_bytes(extension: str, limits: StatementLimits) -> int:
    if extension in TABULAR_EXTENSIONS:
        return bank_excel.MAX_EXCEL_BYTES
    return limits.max_pdf_bytes


def check_content(extension: str, content: bytes) -> None:
    """Verifica che il contenuto corrisponda all'estensione dichiarata."""
    if not content:
        raise SalesImportError("Il file è vuoto", 400)

    if extension == "csv":
        if b"\x00" in content:
            raise SalesImportError("Il file CSV contiene dati binari", 415)
        return

    window = content[:PDF_SIGNATURE_WINDOW]
    if extension == "pdf":
        valid = b"%PDF-" in window
    else:
        valid = any(window.startswith(signature) for signature in _SIGNATURES[extension])

    if not valid:
        raise SalesImportError("Il contenuto del file non corrisponde al formato dichiarato", 415)


def prepare_draft(
    filename: str,
    content: bytes,
    *,
    date_order: str | None,
    limits: StatementLimits,
) -> PreparedDraft:
    extension = extension_of(filename)
    if extension not in SUPPORTED_EXTENSIONS:
        raise SalesImportError("Formato non supportato: usa CSV, XLS, XLSX, PDF, JPEG o PNG", 415)

    check_content(extension, content)

    if extension in TABULAR_EXTENSIONS:
        return _prepare_tabular(filename, content, date_order)

    return _prepare_document(content, extension, date_order, limits)


def _prepare_tabular(filename: str, content: bytes, date_order: str | None) -> PreparedDraft:
    result = parse_sales_file(filename, content, date_order=date_order)
    entries = [_row_entry(row) for row in result.rows]
    needs_review = any(entry["flags"] for entry in entries)
    metadata = {
        "file_format": result.file_format,
        "header_row": result.header_row,
        "header": [_text(value) for value in result.header],
        "preamble": [
            {"source_row": line.source_row, "values": [_text(v) for v in line.values]}
            for line in result.preamble
        ],
        "row_count": len(entries),
        "skipped_count": 0,
        "ocr_used": False,
        "ocr_pages": [],
        "notes": [],
    }
    return PreparedDraft(
        extraction_method="csv",
        extraction_status="review_required" if needs_review else "complete",
        metadata=metadata,
        rows=_positioned(entries),
    )


def _prepare_document(
    content: bytes,
    extension: str,
    date_order: str | None,
    limits: StatementLimits,
) -> PreparedDraft:
    result = parse_sales_document(content, extension, date_order=date_order, limits=limits)
    entries = [_row_entry(row) for row in result.rows]
    entries.extend(_skipped_entry(line) for line in result.skipped)

    needs_review = any(
        entry["flags"] and not _only_informative(entry["flags"]) for entry in entries
    )
    status = EXTRACTION_STATUS_BY_RESULT[result.status]
    if status == "complete" and needs_review:
        status = "review_required"

    if extension in OCR_IMAGE_EXTENSIONS:
        method = "ocr"
    else:
        method = "ocr" if result.ocr_used else "pdf_text"

    metadata = {
        "file_format": extension,
        "page_count": result.page_count,
        "header": list(result.header),
        "period_text": result.period_text,
        "row_count": len(result.rows),
        "skipped_count": len(result.skipped),
        "ocr_used": result.ocr_used,
        "ocr_pages": list(result.ocr_pages),
        "notes": list(result.notes),
    }
    return PreparedDraft(
        extraction_method=method,
        extraction_status=status,
        metadata=metadata,
        rows=_positioned(entries),
    )


def _row_entry(row: SalesRow) -> dict[str, Any]:
    flags = [_flag("parse_issue", issue, "review") for issue in row.issues]
    granularity, sale_date, period_start, period_end, scope_flags = _scope(row)
    flags.extend(scope_flags)

    plu_code, plu_flags = _bounded(row.plu, PLU_CODE_MAX_LENGTH, "plu_code")
    product_name, name_flags = _bounded(row.product, PRODUCT_NAME_MAX_LENGTH, "product_name")
    flags.extend(plu_flags + name_flags)

    return {
        "granularity": granularity,
        "sale_date": sale_date,
        "period_start": period_start,
        "period_end": period_end,
        "source_page": row.source_page,
        "source_row": row.source_row,
        "plu_code": plu_code,
        "product_name": product_name,
        "quantity": row.quantity,
        "total": row.total,
        "original_values": {
            "raw": [_text(value) for value in row.raw],
            "category": row.category,
            "product": row.product,
            "plu": row.plu,
        },
        "flags": flags,
    }


def _skipped_entry(line: ReportLine) -> dict[str, Any]:
    severity = "info" if line.reason in INFORMATIVE_REASONS else "review"
    return {
        "granularity": None,
        "sale_date": None,
        "period_start": None,
        "period_end": None,
        "source_page": line.source_page,
        "source_row": line.source_row,
        "plu_code": None,
        "product_name": None,
        "quantity": None,
        "total": None,
        "original_values": {"text": line.text, "reason": line.reason},
        "flags": [_flag("not_interpreted", line.reason, severity)],
    }


def _scope(row: SalesRow) -> tuple[str | None, Any, Any, Any, list[dict[str, Any]]]:
    """Separa vendite giornaliere e periodi senza inventare date mancanti."""
    if row.sale_date is not None:
        flags = []
        if row.period_start is not None or row.period_end is not None:
            flags.append(_flag(
                "scope_conflict",
                "data e periodo presenti insieme: il periodo resta solo nei valori originali",
                "review",
            ))
        return "day", row.sale_date, None, None, flags

    start, end = row.period_start, row.period_end
    flags = []
    if start is not None and end is not None and start > end:
        flags.append(_flag("period_order", "periodo con date invertite: verificare i valori originali", "review"))
        start = end = None

    if start is None and end is None:
        return None, None, None, None, flags
    return "period", None, start, end, flags


def _bounded(value: str | None, limit: int, field: str) -> tuple[str | None, list[dict[str, Any]]]:
    if value is None or value == "":
        return None, []
    if len(value) > limit:
        return None, [_flag(field, f"valore più lungo di {limit} caratteri: verificare i valori originali", "review")]
    return value, []


def _positioned(entries: list[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    ordered = sorted(
        entries,
        key=lambda entry: (entry["source_page"] or 0, entry["source_row"] or 0),
    )
    rows = []
    for position, entry in enumerate(ordered, start=1):
        rows.append({**entry, "position": position})
    return tuple(rows)


def _flag(code: str, message: str, severity: str) -> dict[str, Any]:
    return {"field": "row", "code": code, "message": message, "severity": severity}


def _only_informative(flags: list[dict[str, Any]]) -> bool:
    return all(flag["severity"] == "info" for flag in flags)


def _text(value: object) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    return str(value)
