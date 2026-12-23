import datetime as dt
import hashlib
import os
import re
import uuid
from decimal import Decimal
from typing import Literal

from fastapi import (
    APIRouter, Depends, File, Form,
    HTTPException, Request, UploadFile,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import config
from app.auth import require_session_csrf
from app.bar_context import (
    BarContext,
    get_active_bar_context,
    revalidate_active_bar_context,
    require_financial_permissions,
    financial_read_scope,
)
from app.database import get_db
from app.models import (
    AuthSession,
    Document,
    SalesImportDraft,
    SalesImportDraftRow,
)
from app.models.bank_import_draft import utc_now
from app.permissions import DelegablePermission
from app.routers.upload_files import document_urls
from app.services.bank_statement_common import get_default_limits
from app.services.sales_import import SalesImportError
from app.services.sales_import_confirmation import (
    SalesConfirmationError,
    confirm_sales_import,
)
from app.services.sales_import_drafts import (
    PLU_CODE_MAX_LENGTH,
    PRODUCT_NAME_MAX_LENGTH,
    SUPPORTED_EXTENSIONS,
    extension_of,
    max_upload_bytes,
    prepare_draft,
)


router = APIRouter(
    prefix="/sales-imports",
    tags=["sales-imports"],
)

DRAFT_STATUSES = {"pending", "confirmed", "discarded", "failed", "voided", "all"}
DUPLICATE_MESSAGE = "Questo report è già stato caricato."
MONTH_PATTERN = r"[0-9]{4}-(0[1-9]|1[0-2])"


def require_upload_access(context):
    require_financial_permissions(
        context,
        DelegablePermission.DOCUMENTS_UPLOAD,
    )
    financial_read_scope(
        context,
        DelegablePermission.DOCUMENTS_VIEW_OWN,
        DelegablePermission.DOCUMENTS_VIEW_ALL,
    )


def sanitized_filename(raw_name):
    filename = (raw_name or "").replace("\\", "/").rsplit("/", 1)[-1]

    if (
        not filename
        or len(filename) > 255
        or any(ord(char) < 32 for char in filename)
    ):
        raise HTTPException(400, "Seleziona un file valido.")

    if extension_of(filename) not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            415,
            "Formato non supportato: usa CSV, XLS, XLSX, PDF, JPEG o PNG.",
        )

    return filename


def is_source_taken(db, bar_id, source_hash):
    """Stesso criterio del vincolo di unicità sulla sorgente.

    Una bozza in attesa conta solo se il documento esiste ancora; una bozza
    confermata blocca il file anche dopo l'eliminazione del documento.
    """
    return db.scalar(
        select(SalesImportDraft.id).where(
            SalesImportDraft.bar_id == bar_id,
            SalesImportDraft.source_sha256 == source_hash,
            or_(
                SalesImportDraft.status == "confirmed",
                (
                    (SalesImportDraft.status == "pending")
                    & SalesImportDraft.document_deleted_at.is_(None)
                ),
            ),
        ).limit(1)
    ) is not None


def draft_to_dict(draft):
    file_url, preview_url = document_urls(draft.document)

    return {
        "id": draft.id,
        "status": draft.status,
        "version": draft.version,
        "extraction_method": draft.extraction_method,
        "extraction_status": draft.extraction_status,
        "extraction_metadata": draft.extraction_metadata,
        "review": review_summary(draft),
        "document": {
            "id": draft.document.id,
            "month": draft.document.month,
            "original_filename": draft.document.original_filename,
            "file_url": file_url,
            "preview_url": preview_url,
        },
        "rows": [
            {
                "id": row.id,
                "position": row.position,
                "granularity": row.granularity,
                "sale_date": row.sale_date.isoformat() if row.sale_date else None,
                "period_start": row.period_start.isoformat() if row.period_start else None,
                "period_end": row.period_end.isoformat() if row.period_end else None,
                "source_page": row.source_page,
                "source_row": row.source_row,
                "plu_code": row.plu_code,
                "product_name": row.product_name,
                "quantity": format(row.quantity, "f") if row.quantity is not None else None,
                "total": format(row.total, "f") if row.total is not None else None,
                "original_values": row.original_values,
                "flags": row.flags,
                "is_deleted": row.is_deleted,
                "edited_at": row.edited_at.isoformat() if row.edited_at else None,
            }
            for row in draft.rows
        ],
    }


def review_summary(draft):
    """Stato di revisione: le pagine OCR mancanti non dipendono dalle righe."""
    ocr_missing = draft.extraction_status in {"partial", "ocr_required"}
    unresolved = sum(
        1
        for row in draft.rows
        if not row.is_deleted
        for flag in row.flags or []
        if flag.get("severity") == "review" and not flag.get("resolved")
    )

    blocking = []

    if ocr_missing:
        blocking.append("ocr_pages_missing")

    if unresolved:
        blocking.append("unresolved_anomalies")

    return {
        "ocr_pages_missing": ocr_missing,
        "ocr_pages": list(draft.extraction_metadata.get("ocr_pages") or []) if ocr_missing else [],
        "unresolved_anomaly_count": unresolved,
        "blocking_reasons": blocking,
    }


def remove_stored_file(path, created_file):
    if not created_file:
        return

    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


@router.post("/drafts", status_code=201)
def create_draft(
    request: Request,
    file: UploadFile = File(...),
    month: str = Form(...),
    date_order: str | None = Form(None),
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    require_upload_access(context)

    if not re.fullmatch(MONTH_PATTERN, month):
        raise HTTPException(422, "Mese non valido.")

    filename = sanitized_filename(file.filename)
    extension = extension_of(filename)
    limits = get_default_limits()

    content = file.file.read(max_upload_bytes(extension, limits) + 1)

    if len(content) > max_upload_bytes(extension, limits):
        raise HTTPException(413, "Il file supera la dimensione consentita.")

    source_hash = hashlib.sha256(content).hexdigest()

    if is_source_taken(db, context.bar.id, source_hash):
        raise HTTPException(409, DUPLICATE_MESSAGE)

    try:
        prepared = prepare_draft(
            filename,
            content,
            date_order=date_order,
            limits=limits,
        )
    except SalesImportError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc

    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True,
    )
    require_upload_access(context)

    if is_source_taken(db, context.bar.id, source_hash):
        raise HTTPException(409, DUPLICATE_MESSAGE)

    stored_filename = f"{uuid.uuid4()}.{extension}"
    file_url = config.get_document_url(stored_filename)
    path = config.get_document_path(stored_filename)

    created_file = False

    try:
        config.ensure_upload_dirs()

        with open(path, "xb") as output:
            created_file = True
            output.write(content)

        document = Document(
            bar_id=context.bar.id,
            created_by_user_id=context.user.id,
            month=month,
            original_filename=filename,
            stored_filename=stored_filename,
            section="other",
            document_type=extension.upper(),
            category="Report vendite PLU",
            result="Report vendite da verificare",
            file_url=file_url,
            preview_url=file_url,
            status="Da verificare",
        )

        draft = SalesImportDraft(
            bar_id=context.bar.id,
            created_by_user_id=context.user.id,
            document=document,
            source_sha256=source_hash,
            extraction_method=prepared.extraction_method,
            extraction_status=prepared.extraction_status,
            status="pending",
            extraction_metadata=prepared.metadata,
        )

        for item in prepared.rows:
            draft.rows.append(
                SalesImportDraftRow(
                    position=item["position"],
                    granularity=item["granularity"],
                    sale_date=item["sale_date"],
                    period_start=item["period_start"],
                    period_end=item["period_end"],
                    source_page=item["source_page"],
                    source_row=item["source_row"],
                    plu_code=item["plu_code"],
                    product_name=item["product_name"],
                    quantity=item["quantity"],
                    total=item["total"],
                    original_values=item["original_values"],
                    flags=item["flags"],
                )
            )

        db.add(draft)
        db.flush()

        response = draft_to_dict(draft)

        db.commit()

    except IntegrityError as exc:
        db.rollback()
        remove_stored_file(path, created_file)
        raise HTTPException(409, DUPLICATE_MESSAGE) from exc
    except Exception:
        db.rollback()
        remove_stored_file(path, created_file)
        raise

    return response


def scoped_drafts(context):
    scope = financial_read_scope(
        context,
        DelegablePermission.DOCUMENTS_VIEW_OWN,
        DelegablePermission.DOCUMENTS_VIEW_ALL,
    )

    query = (
        select(SalesImportDraft)
        .join(Document, Document.id == SalesImportDraft.document_id)
        .where(
            SalesImportDraft.bar_id == context.bar.id,
            Document.bar_id == context.bar.id,
            Document.section == "other",
            Document.category == "Report vendite PLU",
            Document.deleted_at.is_(None),
        )
    )

    if scope == "own":
        query = query.where(
            SalesImportDraft.created_by_user_id == context.user.id,
            Document.created_by_user_id == context.user.id,
        )

    return query


@router.get("/drafts")
def list_drafts(
    request: Request,
    status: str = "pending",
    offset: int = 0,
    limit: int = 50,
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    if status not in DRAFT_STATUSES:
        raise HTTPException(422, "Stato non valido.")

    if offset < 0 or not 1 <= limit <= 100:
        raise HTTPException(422, "Paginazione non valida.")

    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True,
    )

    query = scoped_drafts(context)

    if status != "all":
        query = query.where(SalesImportDraft.status == status)

    drafts = db.scalars(
        query.order_by(SalesImportDraft.id.desc())
        .offset(offset)
        .limit(limit + 1)
    ).all()

    return {
        "items": [
            {
                "id": draft.id,
                "status": draft.status,
                "version": draft.version,
                "document_id": draft.document_id,
                "original_filename": draft.document.original_filename,
                "month": draft.document.month,
                "created_at": draft.created_at.isoformat(),
                "extraction_method": draft.extraction_method,
                "extraction_status": draft.extraction_status,
            }
            for draft in drafts[:limit]
        ],
        "offset": offset,
        "limit": limit,
        "has_more": len(drafts) > limit,
    }


@router.get("/drafts/{draft_id}")
def read_draft(
    draft_id: int,
    request: Request,
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True,
    )

    draft = db.scalar(
        scoped_drafts(context).where(SalesImportDraft.id == draft_id)
    )

    if draft is None:
        raise HTTPException(404, "Bozza di importazione non trovata.")

    return draft_to_dict(draft)


class DraftVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)


class DraftRowFields(DraftVersion):
    product_name: str | None = Field(default=None, max_length=PRODUCT_NAME_MAX_LENGTH)
    plu_code: str | None = Field(default=None, max_length=PLU_CODE_MAX_LENGTH)
    quantity: Decimal | None = Field(
        default=None,
        max_digits=14,
        decimal_places=4,
        ge=0,
        allow_inf_nan=False,
    )
    total: Decimal | None = Field(
        default=None,
        max_digits=14,
        decimal_places=2,
        allow_inf_nan=False,
    )
    sale_date: dt.date | None = None
    period_start: dt.date | None = None
    period_end: dt.date | None = None


class DraftFlagResolution(DraftVersion):
    codes: list[str] = Field(min_length=1, max_length=20)
    note: str | None = Field(default=None, max_length=1000)


class DraftCancel(DraftVersion):
    reason: str = Field(min_length=1, max_length=1000)


class OverlapDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    import_id: int = Field(ge=1)
    decision: Literal["replace_conflicting_import", "exclude_overlapping_rows"]


class DraftConfirmation(DraftVersion):
    model_config = ConfigDict(extra="forbid")

    overlap_decisions: list[OverlapDecision] = Field(
        default_factory=list, max_length=50,
    )


EXTRACTED_FIELDS = (
    "product_name",
    "plu_code",
    "granularity",
    "sale_date",
    "period_start",
    "period_end",
    "quantity",
    "total",
)


def editable_draft(request, db, context, draft_id, version):
    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True,
    )

    require_financial_permissions(
        context,
        DelegablePermission.DOCUMENTS_EDIT,
    )

    draft = get_draft(db, context, draft_id, lock=True)
    check_pending_version(draft, version)

    return draft, context


def reviewable_draft(request, db, context, draft_id, version):
    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True,
    )

    require_financial_permissions(
        context,
        DelegablePermission.DOCUMENTS_REVIEW,
    )

    draft = get_draft(db, context, draft_id, lock=True)
    check_pending_version(draft, version)

    return draft, context


def get_draft(db, context, draft_id, *, lock=False):
    query = scoped_drafts(context).where(SalesImportDraft.id == draft_id)

    if lock:
        query = query.with_for_update(
            of=SalesImportDraft
        ).execution_options(populate_existing=True)

    draft = db.scalar(query)

    if draft is None:
        raise HTTPException(404, "Bozza di importazione non trovata.")

    return draft


def check_pending_version(draft, version):
    if draft.status != "pending":
        raise HTTPException(
            409, "La bozza non è più in attesa di revisione."
        )

    if draft.version != version:
        raise HTTPException(
            409, "La bozza è stata modificata. Ricarica i dati."
        )


def find_row(draft, row_id):
    for row in draft.rows:
        if row.id == row_id:
            return row

    raise HTTPException(404, "Riga non trovata.")


def active_row(draft, row_id):
    row = find_row(draft, row_id)

    if row.is_deleted:
        raise HTTPException(
            409, "La riga è esclusa. Ripristinala per modificarla."
        )

    return row


def serialize_value(value):
    if isinstance(value, Decimal):
        return format(value, "f")

    if isinstance(value, dt.date):
        return value.isoformat()

    return value


def snapshot_extracted(row):
    """Conserva i valori estratti prima della prima modifica di campo."""
    if row.original_values.get("source") == "manual":
        return

    if "extracted_fields" in row.original_values:
        return

    snapshot = {
        field: serialize_value(getattr(row, field))
        for field in EXTRACTED_FIELDS
    }

    row.original_values = {
        **row.original_values,
        "extracted_fields": snapshot,
    }


def check_date(value):
    if value is not None and not 1990 <= value.year <= 2100:
        raise HTTPException(422, "Data non valida.")


def apply_row_fields(row, payload):
    values = payload.model_dump(exclude_unset=True, exclude={"version"})

    if "product_name" in values:
        name = (values["product_name"] or "").strip()

        if not name:
            raise HTTPException(422, "Il nome prodotto è obbligatorio.")

        values["product_name"] = name

    if values.get("plu_code") is not None:
        code = values["plu_code"].strip()

        if not code:
            raise HTTPException(422, "Il codice PLU non può essere vuoto.")

        values["plu_code"] = code

    if "quantity" in values:
        if values["quantity"] is None:
            raise HTTPException(422, "La quantità è obbligatoria.")

        values["quantity"] = values["quantity"].quantize(Decimal("0.0001"))

    if values.get("total") is not None:
        values["total"] = values["total"].quantize(Decimal("0.01"))

    for field in ("sale_date", "period_start", "period_end"):
        check_date(values.get(field))

    # Le date giornaliere e i periodi non si sovrappongono: il valore
    # finale viene validato prima di toccare la riga.
    sale_date = values.get("sale_date", row.sale_date)
    period_start = values.get("period_start", row.period_start)
    period_end = values.get("period_end", row.period_end)

    if sale_date and (period_start or period_end):
        raise HTTPException(
            422,
            "Indica una sola modalità: data giornaliera oppure periodo.",
        )

    if (period_start is None) != (period_end is None):
        raise HTTPException(422, "Indica sia inizio sia fine del periodo.")

    if period_start and period_end and period_start > period_end:
        raise HTTPException(422, "Il periodo non è valido.")

    snapshot_extracted(row)

    for field, value in values.items():
        setattr(row, field, value)

    if sale_date:
        row.granularity = "day"
    elif period_start:
        row.granularity = "period"
    else:
        row.granularity = None


def save_draft_change(db, draft, row, context):
    row.edited_by_user_id = context.user.id
    row.edited_at = utc_now()

    draft.version += 1
    draft.updated_at = utc_now()

    try:
        db.flush()
        response = draft_to_dict(draft)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return response


@router.patch("/drafts/{draft_id}/rows/{row_id}")
def update_draft_row(
    draft_id: int,
    row_id: int,
    payload: DraftRowFields,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = editable_draft(
        request, db, context, draft_id, payload.version,
    )

    row = active_row(draft, row_id)

    if not payload.model_fields_set - {"version"}:
        raise HTTPException(422, "Nessuna modifica indicata.")

    apply_row_fields(row, payload)

    return save_draft_change(db, draft, row, context)


@router.post("/drafts/{draft_id}/rows", status_code=201)
def add_draft_row(
    draft_id: int,
    payload: DraftRowFields,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = editable_draft(
        request, db, context, draft_id, payload.version,
    )

    if len(draft.rows) >= get_default_limits().max_transactions:
        raise HTTPException(422, "Numero massimo di righe raggiunto.")

    if not payload.product_name or payload.quantity is None:
        raise HTTPException(
            422, "Inserisci nome prodotto e quantità."
        )

    if (
        payload.sale_date is None
        and payload.period_start is None
        and payload.period_end is None
    ):
        raise HTTPException(
            422, "Inserisci una data giornaliera oppure un periodo."
        )

    row = SalesImportDraftRow(
        position=max(
            (item.position for item in draft.rows),
            default=0,
        ) + 1,
        original_values={"source": "manual"},
        flags=[],
        is_deleted=False,
    )

    apply_row_fields(row, payload)

    draft.rows.append(row)

    return save_draft_change(db, draft, row, context)


@router.post("/drafts/{draft_id}/rows/{row_id}/exclude")
def exclude_draft_row(
    draft_id: int,
    row_id: int,
    payload: DraftVersion,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = editable_draft(
        request, db, context, draft_id, payload.version,
    )

    row = find_row(draft, row_id)

    if row.is_deleted:
        raise HTTPException(409, "La riga è già esclusa.")

    row.is_deleted = True

    return save_draft_change(db, draft, row, context)


@router.post("/drafts/{draft_id}/rows/{row_id}/restore")
def restore_draft_row(
    draft_id: int,
    row_id: int,
    payload: DraftVersion,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = editable_draft(
        request, db, context, draft_id, payload.version,
    )

    row = find_row(draft, row_id)

    if not row.is_deleted:
        raise HTTPException(409, "La riga non è esclusa.")

    row.is_deleted = False

    return save_draft_change(db, draft, row, context)


@router.post("/drafts/{draft_id}/rows/{row_id}/flags/resolve")
def resolve_row_flags(
    draft_id: int,
    row_id: int,
    payload: DraftFlagResolution,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = reviewable_draft(
        request, db, context, draft_id, payload.version,
    )

    row = active_row(draft, row_id)

    requested = set(payload.codes)
    open_codes = {
        flag.get("code")
        for flag in row.flags or []
        if not flag.get("resolved")
    }

    if not requested <= open_codes:
        raise HTTPException(
            422, "Anomalie aperte non trovate per i codici indicati."
        )

    now = utc_now().isoformat()
    note = payload.note.strip() if payload.note else None

    row.flags = [
        {
            **flag,
            "resolved": True,
            "resolved_by_user_id": context.user.id,
            "resolved_at": now,
            "resolution_note": note,
        }
        if not flag.get("resolved") and flag.get("code") in requested
        else flag
        for flag in row.flags or []
    ]

    return save_draft_change(db, draft, row, context)


@router.post("/drafts/{draft_id}/confirm")
def confirm_draft(
    draft_id: int,
    payload: DraftConfirmation,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = reviewable_draft(
        request, db, context, draft_id, payload.version,
    )

    try:
        confirm_sales_import(
            db, draft, context, payload.overlap_decisions,
        )
        response = draft_to_dict(draft)
        db.commit()
    except SalesConfirmationError as error:
        db.rollback()
        raise HTTPException(
            error.status_code,
            detail={
                "code": error.code,
                "message": error.message,
                **error.details,
            },
        ) from error
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(
            409,
            detail={
                "code": "confirmation_conflict",
                "message": "La bozza è stata confermata o modificata nel frattempo.",
            },
        ) from error
    except Exception:
        db.rollback()
        raise

    return response


@router.post("/drafts/{draft_id}/discard")
def discard_draft(
    draft_id: int,
    payload: DraftCancel,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = reviewable_draft(
        request, db, context, draft_id, payload.version,
    )

    reason = payload.reason.strip()

    if not reason:
        raise HTTPException(422, "Indica il motivo dell'annullamento.")

    try:
        draft.status = "discarded"
        draft.discarded_at = utc_now()
        draft.discarded_by_user_id = context.user.id
        draft.discard_reason = reason
        draft.version += 1
        draft.updated_at = utc_now()

        draft.document.status = "Scartato"
        draft.document.result = "Report vendite scartato"

        db.flush()
        response = draft_to_dict(draft)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return response
