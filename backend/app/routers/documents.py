import csv
import glob
import hashlib
import logging
import os
import re
import uuid
from calendar import monthrange
from io import BytesIO, StringIO

from PIL import Image, ImageDraw, ImageFont
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pdf2image import convert_from_bytes
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.auth import require_session_csrf
from app.bar_context import (
    BarContext, BarPermission, get_active_bar_context, revalidate_active_bar_context,
    require_bar_permission,
    require_financial_permissions,
    financial_read_scope,
)
from app.models import AuthSession
from app.config import (
    UPLOAD_DOCUMENTS_DIR, UPLOAD_PREVIEWS_DIR,
    get_document_path, get_preview_path,
    get_document_url, get_preview_url,
    ensure_upload_dirs
)
from app.permissions import DelegablePermission
from app.models.document import Document
from app.models.bank_import_draft import BankImportDraft, BankImportDraftRow
from app.models.sales_import_draft import SalesImportDraft
from app.models.cash_closure_intake import CashClosureIntake
from app.models.daily_cash_closure import DailyCashClosure
from app.models.transaction import Transaction
from app.routers.upload_files import document_urls, open_upload_file
from app.services import bank_excel, cash_closure_parser, cash_closure_policy, document_ocr
from app.time_utils import to_utc_iso

import datetime as dt
from decimal import Decimal

import pytesseract

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/documents", tags=["documents"])
read_context = require_bar_permission(BarPermission.READ_DOCUMENTS)
upload_context = require_bar_permission(BarPermission.UPLOAD_DOCUMENTS)


def classify_document(filename: str) -> tuple[str, str]:
    extension = filename.rsplit(".", 1)[-1].upper() if "." in filename else "FILE"

    if extension == "PDF":
        return "Documento PDF", "Testo rilevato e pronto per classificazione"

    if extension in {"CSV", "XLS", "XLSX"}:
        return "Documento tabellare", "Dati strutturati rilevati"

    if extension in {"JPG", "JPEG", "PNG", "WEBP"}:
        return "Immagine", "Immagine acquisita per lettura AI"

    if extension == "TXT":
        return "Documento testuale", "Testo acquisito"

    return "Documento generico", "Documento acquisito"


def document_to_dict(
    document: Document,
    transaction_date_range: tuple[dt.date, dt.date] | None = None,
    cash_date: dt.date | None = None,
    bank_draft: BankImportDraft | None = None,
) -> dict:
    file_url, preview_url = document_urls(document)
    result = {
        "id": document.id,
        "month": document.month,
        "original_filename": document.original_filename,
        "stored_filename": document.stored_filename if file_url else "",
        "document_type": document.document_type,
        "category": document.category,
        "result": document.result,
        "file_url": file_url,
        "preview_url": preview_url,
        "status": document.status,
        "created_at": to_utc_iso(document.created_at),
        "section": document.section,
    }

    if document.section == "bank":
        if (
            bank_draft is None
            and document.period_start is not None
            and document.period_end is not None
        ):
            transaction_date_range = (
                document.period_start,
                document.period_end,
            )

        result["bank_import_draft_id"] = (
            bank_draft.id if bank_draft else None
        )
        result["bank_import_status"] = (
            bank_draft.status if bank_draft else None
        )
        result["effective_date"] = (
            transaction_date_range[0].isoformat() if transaction_date_range else None
        )
        result["effective_date_end"] = (
            transaction_date_range[1].isoformat() if transaction_date_range else None
        )
    elif document.section in {"cash", "cash_closure"}:
        result["effective_date"] = cash_date.isoformat() if cash_date else None

    return result


CASH_CLOSURE_UNIQUE_CONSTRAINT = "uq_daily_cash_closures_bar_date_number"


def cash_closure_conflict(
    extracted_data: dict,
    existing_closure: DailyCashClosure | None,
) -> HTTPException:
    formatted_date = extracted_data["date"].strftime("%d/%m/%Y")
    detail = (
        "Questa chiusura cassa è già stata caricata "
        f"({formatted_date} – chiusura n. {extracted_data['closure_number']}"
    )
    if existing_closure is not None:
        formatted_amount = (
            f"{existing_closure.total_amount:,.2f}"
            .replace(",", "X")
            .replace(".", ",")
            .replace("X", ".")
        )
        detail += f" – {formatted_amount} €"
    return HTTPException(
        status_code=409,
        detail=detail + "). Il documento già presente non è stato rielaborato.",
    )


def find_existing_cash_closure(
    db: Session, extracted_data: dict, bar_id: int
) -> DailyCashClosure | None:
    if extracted_data.get("date") is None or not extracted_data.get("closure_number"):
        return None
    return db.scalar(
        select(DailyCashClosure).where(
            DailyCashClosure.bar_id == bar_id,
            DailyCashClosure.date == extracted_data["date"],
            DailyCashClosure.closure_number == extracted_data["closure_number"],
        )
    )


def find_duplicate_cash_intake(
    db: Session,
    source_sha256: str,
    extracted_data: dict,
    bar_id: int,
) -> CashClosureIntake | None:
    duplicate = db.scalar(
        select(CashClosureIntake).where(
            CashClosureIntake.bar_id == bar_id,
            CashClosureIntake.source_sha256 == source_sha256,
        )
    )
    if duplicate is not None:
        return duplicate

    closure_date = extracted_data.get("date")
    closure_number = extracted_data.get("closure_number")
    if closure_date is None or not closure_number:
        return None
    return db.scalar(
        select(CashClosureIntake).where(
            CashClosureIntake.bar_id == bar_id,
            CashClosureIntake.date == closure_date,
            CashClosureIntake.closure_number == closure_number,
            CashClosureIntake.status != "rejected",
        )
    )



def restore_missing_cash_document(
    db: Session,
    *,
    bar_id: int,
    source_sha256: str,
    content: bytes,
) -> bool:
    """Restore only the exact original bytes of a missing cash document."""
    from app import config
    from app.routers.upload_files import open_upload_file, safe_filename

    intake = db.scalar(
        select(CashClosureIntake).where(
            CashClosureIntake.bar_id == bar_id,
            CashClosureIntake.source_sha256 == source_sha256,
        )
    )
    if intake is None or intake.document is None:
        return False

    document = intake.document
    filename = document.stored_filename

    if document.bar_id != bar_id or not safe_filename(filename):
        return False

    expected_url = get_document_url(filename)
    if document.file_url != expected_url:
        return False

    if hashlib.sha256(content).hexdigest() != intake.source_sha256:
        return False

    try:
        existing, _ = open_upload_file(config.UPLOAD_DOCUMENTS_DIR, filename)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        if os.path.lexists(os.path.join(config.UPLOAD_DOCUMENTS_DIR, filename)):
            return False
    else:
        existing.close()
        return False

    directory_fd = os.open(
        config.UPLOAD_DOCUMENTS_DIR,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    )
    try:
        fd = os.open(
            filename,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory_fd,
        )
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
        except Exception:
            os.unlink(filename, dir_fd=directory_fd)
            raise
    except FileExistsError:
        return False
    finally:
        os.close(directory_fd)

    return True

def json_safe(value):
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value


def is_cash_closure_unique_violation(exc: IntegrityError) -> bool | None:
    # PostgreSQL (psycopg2) exposes the violated constraint name; other drivers
    # (e.g. SQLite) do not, in which case None is returned.
    constraint_name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    if constraint_name is None:
        return None
    return constraint_name == CASH_CLOSURE_UNIQUE_CONSTRAINT


def remove_created_upload_files(created_paths: list[str], stored_stem: str) -> None:
    # stored_stem is a fresh uuid, so these globs only match files of this attempt.
    paths = set(created_paths)
    paths.update(glob.glob(os.path.join(UPLOAD_PREVIEWS_DIR, f"{stored_stem}.*")))
    paths.update(glob.glob(os.path.join(UPLOAD_PREVIEWS_DIR, f"{stored_stem}_*.png")))

    for path in paths:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def create_text_preview_image(
    original_filename: str,
    content: bytes,
    extension: str,
    stored_stem: str,
) -> str | None:
    ensure_upload_dirs()

    preview_filename = f"{stored_stem}.png"
    preview_path = get_preview_path(preview_filename)

    text = content.decode("utf-8-sig", errors="replace")

    if extension == "csv":
        reader = csv.reader(StringIO(text))
        lines = []
        for idx, row in enumerate(reader):
            if idx >= 35:
                break
            lines.append("   |   ".join(row))
    else:
        lines = text.splitlines()[:35]

    width = 1200
    padding = 60
    line_height = 32
    height = padding * 2 + 60 + max(1, len(lines)) * line_height

    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)

    try:
        title_font = ImageFont.truetype("DejaVuSans-Bold.ttf", 28)
        text_font = ImageFont.truetype("DejaVuSans.ttf", 22)
    except Exception:
        title_font = ImageFont.load_default()
        text_font = ImageFont.load_default()

    y = padding
    draw.text((padding, y), original_filename, fill="#2b1a10", font=title_font)

    y += 60

    for line in lines:
        draw.text((padding, y), line[:120], fill="#3f2a1d", font=text_font)
        y += line_height

    image.save(preview_path, "PNG")

    return get_preview_url(preview_filename)


def create_pdf_preview_images(
    content: bytes,
    stored_stem: str,
) -> str | None:
    try:
        ensure_upload_dirs()

        pages = convert_from_bytes(content, dpi=130)

        preview_urls = []

        for index, page in enumerate(pages):
            preview_filename = f"{stored_stem}_{index + 1}.png"
            preview_path = get_preview_path(preview_filename)

            page.thumbnail((1200, 1600))
            page.save(preview_path, "PNG")

            preview_urls.append(get_preview_url(preview_filename))

        if not preview_urls:
            return None

        return ",".join(preview_urls)

    except Exception as exc:
        print(f"Errore creazione preview PDF: {exc}")
        return None

def single_month_from_bank_csv(content: bytes) -> str | None:
    try:
        reader = csv.DictReader(StringIO(content.decode("utf-8-sig")))
        if not reader.fieldnames or "date" not in reader.fieldnames:
            return None

        months = {
            dt.date.fromisoformat(row["date"].strip()).strftime("%Y-%m")
            for row in reader
        }
    except (KeyError, UnicodeDecodeError, ValueError):
        return None

    return next(iter(months)) if len(months) == 1 else None


def single_month_from_bank_excel(extension: str, content: bytes) -> str | None:
    try:
        rows = bank_excel.parse_bank_excel(extension, content)
    except bank_excel.BankExcelError:
        return None

    months = {row_date.strftime("%Y-%m") for row_date, _description, _amount in rows}
    return next(iter(months)) if len(months) == 1 else None


def bank_file_extension(filename: str) -> str:
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else "csv"
    return extension if extension in {"csv", *bank_excel.EXCEL_EXTENSIONS} else "csv"


def create_bank_document(
    original_filename: str,
    content: bytes,
    month: str,
    db: Session,
    bar_id: int,
    created_by_user_id: int | None = None,
    *,
    rows: list[tuple[dt.date, str, Decimal]],
) -> tuple[Document, list[str]]:
    extension = bank_file_extension(original_filename)
    is_excel = extension in bank_excel.EXCEL_EXTENSIONS

    period_start = min((row[0] for row in rows), default=None)
    period_end = max((row[0] for row in rows), default=None)

    document_month = month
    if period_start is not None and period_end is not None:
        if period_start.strftime("%Y-%m") == period_end.strftime("%Y-%m"):
            document_month = period_start.strftime("%Y-%m")
    stored_filename = f"{uuid.uuid4()}.{extension}"
    stored_stem = stored_filename.rsplit(".", 1)[0]
    file_path = get_document_path(stored_filename)
    created_paths = [file_path]
    if not is_excel:
        created_paths.append(get_preview_path(f"{stored_stem}.png"))

    try:
        ensure_upload_dirs()
        with open(file_path, "wb") as output:
            output.write(content)

        if is_excel:
            preview_url = None
        else:
            preview_url = create_text_preview_image(
                original_filename=original_filename,
                content=content,
                extension="csv",
                stored_stem=stored_stem,
            )
        category, result = classify_document(original_filename)
        document = Document(
            bar_id=bar_id,
            created_by_user_id=created_by_user_id,
            month=document_month,
            period_start=period_start,
            period_end=period_end,
            original_filename=original_filename,
            stored_filename=stored_filename,
            document_type=extension.upper(),
            category=category,
            result=result,
            file_url=get_document_url(stored_filename),
            preview_url=preview_url or get_document_url(stored_filename),
            status="Elaborato",
            section="bank",
        )
        db.add(document)
        db.flush()
        return document, created_paths
    except Exception:
        for path in created_paths:
            if os.path.exists(path):
                os.remove(path)
        raise

def extract_text_from_document(content: bytes, extension: str) -> str:
    """Lettura principale: pagina intera, nessun ritaglio."""
    if extension == "pdf" or extension in document_ocr.IMAGE_EXTENSIONS:
        _, text = next(
            document_ocr.iter_attempt_texts(
                content,
                extension,
                (document_ocr.PRIMARY_ATTEMPT,),
                renderer=convert_from_bytes,
            )
        )
        return text

    return content.decode("utf-8-sig", errors="replace")


def extract_alternate_texts(content: bytes, extension: str):
    """Letture alternative (lazy). Se il documento non è rileggibile non produce nulla."""
    if extension != "pdf" and extension not in document_ocr.IMAGE_EXTENSIONS:
        return
    try:
        yield from document_ocr.iter_attempt_texts(
            content,
            extension,
            document_ocr.ALTERNATE_ATTEMPTS,
            renderer=convert_from_bytes,
        )
    except (document_ocr.DocumentReadError, pytesseract.TesseractError, RuntimeError):
        return


GENERIC_TOTAL_WARNING = (
    "Il totale è stato letto da un'etichetta generica (es. TOTALE) e non è confermato "
    "da contanti ed elettronici: verifica l'importo sul documento originale."
)


def build_cash_closure_warnings(extracted_data: dict) -> list[str]:
    warnings = []
    cash_amount = extracted_data["cash_amount"]
    card_amount = extracted_data["card_amount"]
    diagnostics = extracted_data.get("diagnostics") or {}
    other_payments_total = diagnostics.get("other_payments_total") or Decimal("0.00")

    if cash_amount is None:
        warnings.append(
            "Contanti non rilevati: verifica l'importo sul documento originale."
        )
    if card_amount is None:
        warnings.append(
            "Pagamenti elettronici non rilevati: verifica l'importo sul documento originale."
        )
    # Il totale può comprendere altre modalità (buoni pasto, ticket...): la
    # differenza è solo segnalata, mai considerata un errore certo.
    if (
        extracted_data["total_amount"] is not None
        and cash_amount is not None
        and card_amount is not None
        and extracted_data["total_amount"] != cash_amount + card_amount + other_payments_total
    ):
        warnings.append(
            "Il totale non coincide con la somma di contanti e pagamenti elettronici. "
            "Verifica eventuali altri metodi di pagamento."
        )
    if diagnostics.get("total_label") == "generic" and not diagnostics.get("total_corroborated"):
        warnings.append(GENERIC_TOTAL_WARNING)
    for field_name, details in (diagnostics.get("fields") or {}).items():
        competing = details.get("competing", [])
        if details.get("status") == "ok" and len(competing) > 1:
            warnings.append(
                f"Il campo «{field_name}» aveva più valori possibili "
                f"({', '.join(competing)}): è stato scelto quello confermato o "
                "coerente con gli altri importi. Verifica sul documento originale."
            )

    return warnings


def find_possible_duplicate_cash_closures(
    db: Session, extracted_data: dict, bar_id: int
) -> list[DailyCashClosure]:
    """Chiusure con lo stesso totale ma data o numero diversi (non è un duplicato certo)."""
    return list(
        db.scalars(
            select(DailyCashClosure).where(
                DailyCashClosure.bar_id == bar_id,
                DailyCashClosure.total_amount == extracted_data["total_amount"],
                or_(
                    (DailyCashClosure.date == extracted_data["date"])
                    & (DailyCashClosure.closure_number != extracted_data["closure_number"]),
                    (DailyCashClosure.closure_number == extracted_data["closure_number"])
                    & (DailyCashClosure.date != extracted_data["date"]),
                ),
            )
        ).all()
    )


def possible_duplicate_warnings(closures: list[DailyCashClosure]) -> list[str]:
    return [
        "Esiste già una chiusura con lo stesso totale "
        f"({closure.date.strftime('%d/%m/%Y')} – chiusura n. {closure.closure_number}): "
        "verifica che non sia un duplicato letto con data o numero diversi."
        for closure in closures
    ]


def extract_daily_cash_closure(content: bytes, extension: str) -> dict:
    text = extract_text_from_document(content, extension)
    logger.debug("Testo OCR chiusura cassa:\n%s", text)

    extraction = cash_closure_parser.ClosureExtraction(text)

    # La seconda lettura parte solo se la prima lascia anomalie o campi incerti.
    if extraction.needs_second_read():
        for attempt_name, alternate_text in extract_alternate_texts(content, extension):
            extraction.merge_text(alternate_text, attempt_name)
            if not extraction.needs_second_read():
                break
        extraction.mark_second_read_unavailable()

    return extraction.to_result()


def check_document_upload_permission(
    context: BarContext, section: str
) -> None:
    if section not in {"cash", "cash_closure", "bank", "other"}:
        raise HTTPException(
            status_code=422,
            detail="Sezione documento non valida.",
        )

    permission = (
        DelegablePermission.CASH_CLOSURES_UPLOAD
        if section in {"cash", "cash_closure"}
        else DelegablePermission.DOCUMENTS_UPLOAD
    )
    require_financial_permissions(context, permission)


def revalidate_upload_context(
    request: Request,
    db: Session,
    bar_id: int,
    section: str,
    *,
    lock: bool = False,
) -> None:
    current_context = revalidate_active_bar_context(
        request, db, bar_id, lock=lock
    )
    upload_context(current_context)
    check_document_upload_permission(current_context, section)


@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    month: str = Form(...),
    section: str = Form("other"),
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(upload_context),
    db: Session = Depends(get_db),
) -> dict:
    if "bar_id" in await request.form():
        raise HTTPException(status_code=422, detail="bar_id must not be supplied")
    check_document_upload_permission(context, section)
    if not file.filename:
        raise HTTPException(status_code=400, detail="file is required")

    if not month:
        raise HTTPException(status_code=400, detail="month is required")

    content = await file.read()
    print("UPLOAD SECTION:", section)
    print("UPLOAD FILENAME:", file.filename)
    if not content:
        raise HTTPException(status_code=400, detail="uploaded file is empty")

    extension = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else "bin"
    if not re.fullmatch(r"[a-z0-9]{1,16}", extension):
        raise HTTPException(status_code=400, detail="invalid file extension")
    document_month = month
    period_start = None
    period_end = None
    extracted_data = None
    cash_classification = None
    source_sha256 = None
    cash_warnings: list[str] = []
    bar_id = context.bar.id

    if section == "bank" and extension in {"csv", *bank_excel.EXCEL_EXTENSIONS}:
        # Import locally to avoid the circular router dependency.
        from app.routers.imports import parse_bank_file

        try:
            bank_rows = parse_bank_file(file.filename, content)
        except HTTPException as exc:
            if exc.status_code not in {400, 413, 422}:
                raise
            bank_rows = []

        if bank_rows:
            period_start = min(row[0] for row in bank_rows)
            period_end = max(row[0] for row in bank_rows)

            if period_start.strftime("%Y-%m") == period_end.strftime("%Y-%m"):
                document_month = period_start.strftime("%Y-%m")
        elif extension == "csv":
            document_month = single_month_from_bank_csv(content) or month

    if section in {"cash", "cash_closure"}:
        source_sha256 = hashlib.sha256(content).hexdigest()
        try:
            extracted_data = extract_daily_cash_closure(content, extension)
        except document_ocr.DocumentReadError:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Il documento non è leggibile. "
                    "Carica un'immagine o un PDF valido e più leggibile."
                ),
            )
        cash_classification = cash_closure_policy.classify_closure(extracted_data)
        if cash_classification == cash_closure_policy.REJECT:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Il documento non contiene evidenze sufficienti per riconoscere "
                    "una chiusura di cassa."
                ),
            )
        revalidate_upload_context(request, db, bar_id, section)
        existing_intake = db.scalar(
            select(CashClosureIntake).where(
                CashClosureIntake.bar_id == bar_id,
                CashClosureIntake.source_sha256 == source_sha256,
            )
        )
        if existing_intake is not None:
            revalidate_upload_context(request, db, bar_id, section, lock=True)
            if restore_missing_cash_document(
                db,
                bar_id=bar_id,
                source_sha256=source_sha256,
                content=content,
            ):
                return {
                    **document_to_dict(
                        existing_intake.document,
                        cash_date=existing_intake.date,
                    ),
                    "restored_original": True,
                }

        existing_closure = find_existing_cash_closure(db, extracted_data, bar_id)
        if existing_closure:
            raise cash_closure_conflict(extracted_data, existing_closure)
        duplicate_intake = find_duplicate_cash_intake(
            db, source_sha256, extracted_data, bar_id
        )
        if duplicate_intake:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Questo documento o questa chiusura è già stata importata. "
                    "Il documento già presente non è stato rielaborato."
                ),
            )
        cash_warnings = build_cash_closure_warnings(extracted_data)
        if extracted_data.get("date") is not None and extracted_data.get("total_amount") is not None:
            cash_warnings.extend(
                possible_duplicate_warnings(
                    find_possible_duplicate_cash_closures(db, extracted_data, bar_id)
                )
            )

    revalidate_upload_context(request, db, bar_id, section)

    ensure_upload_dirs()

    stored_filename = f"{uuid.uuid4()}.{extension}"
    stored_stem = stored_filename.rsplit(".", 1)[0]

    file_path = get_document_path(stored_filename)
    created_paths = [file_path]

    try:
        with open(file_path, "wb") as output:
            output.write(content)

        file_url = get_document_url(stored_filename)
        preview_url = file_url
        generated_preview_url = None

        if extension == "pdf":
            generated_preview_url = create_pdf_preview_images(
                content=content,
                stored_stem=stored_stem,
            )

        elif extension in {"csv", "txt"}:
            generated_preview_url = create_text_preview_image(
                original_filename=file.filename,
                content=content,
                extension=extension,
                stored_stem=stored_stem,
            )

        if generated_preview_url:
            preview_url = generated_preview_url

        category, result = classify_document(file.filename)

        if extracted_data and extracted_data.get("date") is not None:
            document_month = extracted_data["date"].strftime("%Y-%m")

        document = Document(
            bar_id=bar_id,
            created_by_user_id=context.user.id,
            month=document_month,
            period_start=period_start,
            period_end=period_end,
            original_filename=file.filename,
            stored_filename=stored_filename,
            document_type=extension.upper(),
            category=category,
            result=result,
            file_url=file_url,
            preview_url=preview_url,
            status="Da verificare" if extracted_data else "Elaborato",
            section=section,
        )

        db.add(document)
        db.flush()

        if extracted_data:
            diagnostics = extracted_data.get("diagnostics") or {}
            db.add(
                CashClosureIntake(
                    bar_id=bar_id,
                    document_id=document.id,
                    source_sha256=source_sha256,
                    classification=cash_closure_policy.SAVE_FOR_REVIEW,
                    status="pending",
                    date=extracted_data.get("date"),
                    closure_number=extracted_data.get("closure_number"),
                    total_amount=extracted_data.get("total_amount"),
                    cash_amount=extracted_data.get("cash_amount"),
                    card_amount=extracted_data.get("card_amount"),
                    ocr_values=json_safe(extracted_data),
                    anomalies=list(diagnostics.get("anomalies") or []),
                )
            )

        db.flush()
        revalidate_upload_context(request, db, bar_id, section, lock=True)
        db.commit()
    except Exception as exc:
        db.rollback()
        remove_created_upload_files(created_paths, stored_stem)

        if extracted_data and isinstance(exc, IntegrityError):
            is_unique_violation = is_cash_closure_unique_violation(exc)
            duplicate_intake = find_duplicate_cash_intake(
                db,
                source_sha256 or "",
                extracted_data,
                bar_id,
            )
            existing_closure = find_existing_cash_closure(db, extracted_data, bar_id)
            # Without a constraint name (non-PostgreSQL), fall back to checking
            # that the competing closure now exists.
            if duplicate_intake is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Questo documento o questa chiusura è già stata importata. "
                        "Il documento già presente non è stato rielaborato."
                    ),
                ) from exc
            if is_unique_violation or (
                is_unique_violation is None and existing_closure is not None
            ):
                raise cash_closure_conflict(extracted_data, existing_closure) from exc
        raise

    db.refresh(document)

    cash_date = extracted_data.get("date") if extracted_data else None
    response = document_to_dict(document, cash_date=cash_date)
    if extracted_data:
        response["warnings"] = cash_warnings
        response["cash_closure_classification"] = cash_classification
        if extracted_data.get("diagnostics"):
            response["extraction"] = cash_closure_parser.public_summary(
                extracted_data["diagnostics"]
            )
    return response


@router.get("")
def list_documents(
    month: str | None = None,
    context: BarContext = Depends(read_context),
    db: Session = Depends(get_db),
) -> list[dict]:
    scope = financial_read_scope(
        context,
        DelegablePermission.DOCUMENTS_VIEW_OWN,
        DelegablePermission.DOCUMENTS_VIEW_ALL,
    )

    query = select(Document).where(
        Document.bar_id == context.bar.id,
        Document.deleted_at.is_(None),
    )

    if scope == "own":
        query = query.where(
            Document.created_by_user_id == context.user.id
        )

    if month and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month) and int(month[:4]) > 0:
        year, month_number = map(int, month.split("-"))
        start = dt.date(year, month_number, 1)
        end = dt.date(year, month_number, monthrange(year, month_number)[1])
        closure_date = (
            select(DailyCashClosure.date)
            .where(
                DailyCashClosure.document_id == Document.id,
                DailyCashClosure.bar_id == context.bar.id,
            )
            .order_by(DailyCashClosure.date)
            .limit(1)
            .scalar_subquery()
        )
        pending_date = (
            select(CashClosureIntake.date)
            .where(
                CashClosureIntake.document_id == Document.id,
                CashClosureIntake.bar_id == context.bar.id,
                CashClosureIntake.status == "pending",
                CashClosureIntake.closure_id.is_(None),
            )
            .scalar_subquery()
        )
        effective_cash_date = func.coalesce(closure_date, pending_date)
        is_cash = Document.section.in_(("cash", "cash_closure"))
        is_bank = Document.section == "bank"

        bank_dates = (
            select(BankImportDraftRow.id)
            .join(
                BankImportDraft,
                BankImportDraft.id == BankImportDraftRow.draft_id,
            )
            .where(
                BankImportDraft.document_id == Document.id,
                BankImportDraft.bar_id == context.bar.id,
                BankImportDraftRow.is_deleted.is_(False),
                BankImportDraftRow.booking_date.is_not(None),
            )
            .correlate(Document)
        )

        has_bank_dates = bank_dates.exists()

        has_bank_dates_in_month = bank_dates.where(
            BankImportDraftRow.booking_date.between(start, end)
        ).exists()

        query = query.where(
            or_(
                and_(
                    ~is_cash,
                    ~is_bank,
                    Document.month == month,
                ),
                and_(
                    is_bank,
                    or_(
                        has_bank_dates_in_month,
                        and_(
                            ~has_bank_dates,
                            Document.month == month,
                        ),
                    ),
                ),
                and_(
                    is_cash,
                    or_(
                        effective_cash_date.between(start, end),
                        and_(effective_cash_date.is_(None), Document.month == month),
                    ),
                ),
            )
        )
    elif month:
        query = query.where(Document.month == month)

    documents = db.scalars(query.order_by(Document.created_at.desc())).all()
    bank_document_ids = [document.id for document in documents if document.section == "bank"]
    cash_document_ids = [
        document.id for document in documents if document.section in {"cash", "cash_closure"}
    ]
    transaction_date_ranges = {}
    cash_dates = {}
    bank_drafts = {}

    if bank_document_ids:
        drafts = db.scalars(
            select(BankImportDraft).where(
                BankImportDraft.document_id.in_(bank_document_ids),
                BankImportDraft.bar_id == context.bar.id,
            )
        ).all()

        bank_drafts = {
            draft.document_id: draft for draft in drafts
        }

    if bank_document_ids:
        date_rows = db.execute(
            select(
                Transaction.document_id,
                func.min(Transaction.date),
                func.max(Transaction.date),
            )
            .where(
                Transaction.document_id.in_(bank_document_ids),
                Transaction.bar_id == context.bar.id,
            )
            .group_by(Transaction.document_id)
        ).all()
        transaction_date_ranges = {
            document_id: (minimum_date, maximum_date)
            for document_id, minimum_date, maximum_date in date_rows
        }

    # PDF bancari: intervallo completo dei movimenti della bozza,
    # inclusi quelli esclusi dall'importazione perché duplicati.
    if bank_drafts:
        draft_date_rows = db.execute(
            select(
                BankImportDraft.document_id,
                func.min(BankImportDraftRow.booking_date),
                func.max(BankImportDraftRow.booking_date),
            )
            .join(
                BankImportDraftRow,
                BankImportDraftRow.draft_id == BankImportDraft.id,
            )
            .where(
                BankImportDraft.document_id.in_(list(bank_drafts)),
                BankImportDraft.bar_id == context.bar.id,
                BankImportDraftRow.booking_date.is_not(None),
                BankImportDraftRow.is_deleted.is_(False),
            )
            .group_by(BankImportDraft.document_id)
        ).all()

        transaction_date_ranges.update({
            document_id: (minimum_date, maximum_date)
            for document_id, minimum_date, maximum_date in draft_date_rows
        })

    if cash_document_ids:
        cash_rows = db.execute(
            select(DailyCashClosure.document_id, func.min(DailyCashClosure.date))
            .where(
                DailyCashClosure.document_id.in_(cash_document_ids),
                DailyCashClosure.bar_id == context.bar.id,
            )
            .group_by(DailyCashClosure.document_id)
        ).all()
        cash_dates = {document_id: cash_date for document_id, cash_date in cash_rows}
        pending_rows = db.execute(
            select(CashClosureIntake.document_id, CashClosureIntake.date)
            .where(
                CashClosureIntake.document_id.in_(cash_document_ids),
                CashClosureIntake.bar_id == context.bar.id,
                CashClosureIntake.status == "pending",
                CashClosureIntake.closure_id.is_(None),
            )
        ).all()
        for document_id, cash_date in pending_rows:
            if document_id not in cash_dates:
                cash_dates[document_id] = cash_date

    return [
        document_to_dict(
            document,
            transaction_date_ranges.get(document.id),
            cash_dates.get(document.id),
            bank_drafts.get(document.id),
        )
        for document in documents
    ]


@router.get("/{document_id}/table-preview")
def bank_document_table_preview(
    document_id: int,
    request: Request,
    context: BarContext = Depends(read_context),
    db: Session = Depends(get_db),
) -> dict:
    context = revalidate_active_bar_context(request, db, context.bar.id, lock=True)
    read_context(context)
    scope = financial_read_scope(
        context,
        DelegablePermission.DOCUMENTS_VIEW_OWN,
        DelegablePermission.DOCUMENTS_VIEW_ALL,
    )
    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.bar_id == context.bar.id,
            Document.section == "bank",
            Document.deleted_at.is_(None),
        )
    )
    extension = (
        document.stored_filename.rsplit(".", 1)[-1].lower()
        if document is not None and "." in document.stored_filename
        else ""
    )
    if (
        document is None
        or extension not in bank_excel.EXCEL_EXTENSIONS
        or not document_urls(document)[0]
        or (scope == "own" and document.created_by_user_id != context.user.id)
    ):
        raise HTTPException(status_code=404, detail="document not found")

    directory = os.path.dirname(get_document_path(document.stored_filename))
    stored_file, _size = open_upload_file(directory, document.stored_filename)
    with stored_file:
        content = stored_file.read(bank_excel.MAX_EXCEL_BYTES + 1)

    try:
        rows = bank_excel.parse_bank_excel(extension, content)
    except bank_excel.BankExcelError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return {
        "fields": list(bank_excel.REQUIRED_HEADERS),
        "rows": [
            {
                "date": row_date.isoformat(),
                "description": description,
                "amount": format(amount, "f"),
            }
            for row_date, description, amount in rows
        ],
    }


@router.delete("/{document_id}")
def delete_document(
    document_id: int,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
) -> dict:
    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True
    )

    document = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.bar_id == context.bar.id,
            Document.deleted_at.is_(None),
        )
    )

    if not document:
        raise HTTPException(status_code=404, detail="document not found")

    for model in (DailyCashClosure, CashClosureIntake, Transaction):
        inconsistent_link = db.scalar(
            select(model.id).where(
                model.document_id == document.id,
                or_(model.bar_id.is_(None), model.bar_id != context.bar.id),
            ).limit(1)
        )
        if inconsistent_link is not None:
            raise HTTPException(status_code=409, detail="inconsistent document links")

    inconsistent_closure = db.scalar(
        select(CashClosureIntake.id)
        .join(DailyCashClosure, DailyCashClosure.id == CashClosureIntake.closure_id)
        .where(
            or_(
                CashClosureIntake.document_id == document.id,
                DailyCashClosure.document_id == document.id,
            ),
            or_(
                CashClosureIntake.bar_id.is_(None),
                CashClosureIntake.bar_id != context.bar.id,
                DailyCashClosure.bar_id.is_(None),
                DailyCashClosure.bar_id != context.bar.id,
                CashClosureIntake.document_id != DailyCashClosure.document_id,
                DailyCashClosure.document_id.is_(None),
            ),
        ).limit(1)
    )
    if inconsistent_closure is not None:
        raise HTTPException(status_code=409, detail="inconsistent document links")

    cash_closures = db.scalars(
        select(DailyCashClosure).where(
            DailyCashClosure.document_id == document.id,
            DailyCashClosure.bar_id == context.bar.id,
        )
    ).all()

    intakes = db.scalars(
        select(CashClosureIntake).where(
            CashClosureIntake.document_id == document.id,
            CashClosureIntake.bar_id == context.bar.id,
        )
    ).all()
    is_cash_document = (
        document.section in {"cash", "cash_closure"}
        or bool(cash_closures)
        or bool(intakes)
    )

    required_permission = (
        DelegablePermission.CASH_CLOSURES_DELETE
        if is_cash_document
        else DelegablePermission.DOCUMENTS_DELETE
    )

    require_financial_permissions(context, required_permission)

    if document.section == "bank" and not is_cash_document:
        scope = financial_read_scope(
            context,
            DelegablePermission.DOCUMENTS_VIEW_OWN,
            DelegablePermission.DOCUMENTS_VIEW_ALL,
        )

        if (
            scope == "own"
            and document.created_by_user_id != context.user.id
        ):
            raise HTTPException(
                status_code=404, detail="document not found"
            )

    linked_bank_draft = db.scalar(
        select(BankImportDraft).where(
            BankImportDraft.document_id == document.id
        ).with_for_update()
    )

    if linked_bank_draft is not None:
        if (
            linked_bank_draft.bar_id != context.bar.id
            or document.section != "bank"
            or is_cash_document
        ):
            raise HTTPException(
                status_code=409,
                detail="inconsistent document links",
            )

    linked_sales_draft_id = db.scalar(
        select(SalesImportDraft.id).where(
            SalesImportDraft.document_id == document.id
        )
    )

    if linked_sales_draft_id is not None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Il documento è collegato a una bozza di importazione PLU "
                "e non può essere eliminato."
            ),
        )

    if any(intake.status == "approved" for intake in intakes):
        raise HTTPException(
            status_code=409,
            detail=(
                "Il documento è collegato a una chiusura approvata "
                "e non può essere eliminato definitivamente."
            ),
        )

    for intake in intakes:
        db.delete(intake)

    for cash_closure in cash_closures:
        db.delete(cash_closure)

    if document.section == "bank" and not is_cash_document:
        document.deleted_at = dt.datetime.now(dt.timezone.utc)
        document.deleted_by_user_id = context.user.id

        if linked_bank_draft is not None:
            linked_bank_draft.document_deleted_at = document.deleted_at
            linked_bank_draft.version += 1

    else:
        db.delete(document)
    db.commit()

    return {"ok": True, "deleted_document_id": document_id}