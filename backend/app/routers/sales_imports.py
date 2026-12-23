import hashlib
import os
import re
import uuid

from fastapi import (
    APIRouter, Depends, File, Form,
    HTTPException, Request, UploadFile,
)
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
from app.permissions import DelegablePermission
from app.routers.upload_files import document_urls
from app.services.bank_statement_common import get_default_limits
from app.services.sales_import import SalesImportError
from app.services.sales_import_drafts import (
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
            }
            for row in draft.rows
        ],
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
