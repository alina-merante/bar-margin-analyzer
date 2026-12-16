import hashlib
import os
import re
import uuid

from fastapi import (
    APIRouter, Depends, File, Form,
    HTTPException, Request, UploadFile,
)
from sqlalchemy import func, select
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
    BankImportDraft,
    BankImportDraftRow,
    Transaction,
)
from app.permissions import DelegablePermission
from app.services.bank_statement_common import (
    BankStatementError,
    get_default_limits,
)
from app.services.bank_balance import (
    StatementBalances,
    calculate_balance,
    calculate_running_balances,
)
from app.services.bank_pdf_text import extract_pdf_pages
from app.services.bank_statement_parser import parse_statement
from app.routers.upload_files import document_urls


router = APIRouter(
    prefix="/bank-imports",
    tags=["bank-imports"],
)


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


def duplicate_candidates(db, draft):
    counts = {}
    candidates = {}

    for row in draft.rows:
        if (
            row.is_deleted
            or row.booking_date is None
            or not row.description
            or row.amount is None
        ):
            continue

        description = row.description.strip()
        counterparty = extract_counterparty(description)

        key = (
            row.booking_date,
            description,
            row.amount,
            counterparty,
        )

        if key not in counts:
            counts[key] = db.scalar(
                select(func.count(Transaction.id)).where(
                    Transaction.bar_id == draft.bar_id,
                    Transaction.date == row.booking_date,
                    Transaction.description == description,
                    Transaction.amount == row.amount,
                    Transaction.counterparty == counterparty,
                )
            )

        if counts[key]:
            candidates[row.id] = counts[key]

    return candidates


def review_balance_check(draft):
    metadata = draft.extraction_metadata
    original = metadata.get("balances") or {}

    def money(key):
        value = original.get(key)
        return Decimal(value) if value is not None else None

    balances = StatementBalances(
        opening=money("opening"),
        closing=money("closing"),
        total_debits=money("total_debits"),
        total_credits=money("total_credits"),
    )

    active_rows = [
        row for row in draft.rows if not row.is_deleted
    ]

    incomplete_rows = [
        row for row in active_rows
        if row.booking_date is None
        or not (row.description or "").strip()
        or row.amount is None
    ]

    amounts = [
        row.amount for row in active_rows
        if row.amount is not None
    ]

    result = calculate_balance(amounts, balances).to_dict()

    result.update({
        "active_rows": len(active_rows),
        "incomplete_rows": len(incomplete_rows),
        "total_credits": format(
            sum((a for a in amounts if a > 0), Decimal("0.00")), "f"
        ),
        "total_debits": format(
            -sum((a for a in amounts if a < 0), Decimal("0.00")), "f"
        ),
        "calculated_closing": (
            format(balances.opening + sum(amounts, Decimal("0.00")), "f")
            if balances.opening is not None and amounts
            else None
        ),
        "requires_ocr": bool(metadata.get("requires_ocr")),
    })

    result["calculation_complete"] = bool(
        active_rows
        and not incomplete_rows
        and not result["requires_ocr"]
    )

    if not result["calculation_complete"]:
        result["status"] = "not_available"
        result["totals_status"] = "not_available"
        result["actual"] = None
        result["difference"] = None
        result["calculated_closing"] = None
        result["total_credits"] = None
        result["total_debits"] = None
        result["debit_credit_inversion_suspected"] = False

    structure_changed = (
        any(
            row.is_deleted
            and row.original_values.get("source") != "manual"
            for row in draft.rows
        )
        or any(
            "booking_date" not in row.original_values
            or row.original_values.get("booking_date")
                != row.booking_date.isoformat()
            for row in active_rows
            if row.booking_date is not None
        )
    )

    result["running_balance_row_ids"] = []

    if (
        active_rows
        and not incomplete_rows
        and not result["requires_ocr"]
        and not structure_changed
    ):
        status, inconsistent = calculate_running_balances([
            (
                row.amount,
                Decimal(row.original_values["running_balance"])
                if row.original_values.get("running_balance") is not None
                else None,
            )
            for row in active_rows
        ], opening=balances.opening, closing=balances.closing)

        result["running_balance_status"] = status
        result["running_balance_row_ids"] = [
            active_rows[index].id for index in inconsistent
        ]

    result["running_balance_structure_changed"] = structure_changed

    original_running_status = (
        metadata.get("balance_check") or {}
    ).get("running_balance_status", "not_available")

    result["original_running_balance_status"] = original_running_status

    result["unresolved_original_running_balance"] = (
        original_running_status == "mismatch"
        and result["running_balance_status"] == "not_available"
    )

    return result


def public_confirmation_result(draft):
    if draft.confirmation_result is None:
        return None

    return {
        key: value
        for key, value in draft.confirmation_result.items()
        if key != "previous_confirmation_draft_id"
    }


def draft_to_dict(draft):
    file_url, preview_url = document_urls(draft.document)

    return {
        "id": draft.id,
        "status": draft.status,
        "version": draft.version,
        "extraction_method": draft.extraction_method,
        "extraction_metadata": draft.extraction_metadata,
        "review_balance_check": review_balance_check(draft),
        "confirmation_result": public_confirmation_result(draft),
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
                "booking_date": (
                    row.booking_date.isoformat()
                    if row.booking_date else None
                ),
                "value_date": (
                    row.value_date.isoformat()
                    if row.value_date else None
                ),
                "description": row.description,
                "amount": (
                    format(row.amount, "f")
                    if row.amount is not None else None
                ),
                "original_values": row.original_values,
                "flags": row.flags,
                "is_deleted": row.is_deleted,
            }
            for row in draft.rows
        ],
    }


@router.post("/drafts", status_code=201)
def create_draft(
    request: Request,
    file: UploadFile = File(...),
    month: str = Form(...),
    auto_import: bool = Form(False),
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    require_upload_access(context)

    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
        raise HTTPException(422, "Mese non valido.")

    filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]

    if (
        not filename.lower().endswith(".pdf")
        or len(filename) > 255
        or any(ord(char) < 32 for char in filename)
    ):
        raise HTTPException(400, "Seleziona un documento PDF valido.")

    limits = get_default_limits()

    content = file.file.read(limits.max_pdf_bytes + 1)

    if len(content) > limits.max_pdf_bytes:
        raise HTTPException(413, "Il documento supera la dimensione consentita.")

    source_hash = hashlib.sha256(content).hexdigest()

    try:
        extraction = extract_pdf_pages(content, limits=limits)
        result = parse_statement(extraction.pages, limits=limits)
    except BankStatementError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc

    if len(result.transactions) + len(result.invalid_rows) > limits.max_transactions:
        raise HTTPException(422, "Il documento contiene troppe righe.")

    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True,
    )
    require_upload_access(context)

    duplicate = db.scalar(
        select(BankImportDraft.id).where(
            BankImportDraft.bar_id == context.bar.id,
            BankImportDraft.source_sha256 == source_hash,
            BankImportDraft.status.in_(["pending", "confirmed"]),
            BankImportDraft.document_deleted_at.is_(None),
        )
    )

    if duplicate is not None:
        raise HTTPException(
            409,
            "Questo documento è già stato caricato.",
        )

    previously_confirmed = db.scalar(
        select(BankImportDraft).where(
            BankImportDraft.bar_id == context.bar.id,
            BankImportDraft.source_sha256 == source_hash,
            BankImportDraft.status == "confirmed",
            BankImportDraft.document_deleted_at.is_not(None),
        ).order_by(
            BankImportDraft.confirmed_at.asc(),
            BankImportDraft.id.asc(),
        ).limit(1)
    )

    if previously_confirmed is not None:
        scope = financial_read_scope(
            context,
            DelegablePermission.DOCUMENTS_VIEW_OWN,
            DelegablePermission.DOCUMENTS_VIEW_ALL,
        )

        if scope == "own" and (
            previously_confirmed.created_by_user_id != context.user.id
            or previously_confirmed.document.created_by_user_id
            != context.user.id
        ):
            raise HTTPException(
                409,
                "Questo documento è già stato caricato.",
            )

    stored_filename = f"{uuid.uuid4()}.pdf"
    file_url = config.get_document_url(stored_filename)
    path = config.get_document_path(stored_filename)

    metadata = result.to_dict()
    metadata.pop("transactions")
    metadata.pop("invalid_rows")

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
            section="bank",
            document_type="PDF",
            category="Estratto conto",
            result="Estratto conto da verificare",
            file_url=file_url,
            preview_url=file_url,
            status="Da verificare",
        )

        draft = BankImportDraft(
            bar_id=context.bar.id,
            created_by_user_id=context.user.id,
            document=document,
            source_sha256=source_hash,
            extraction_method="pdf_text",
            status="pending",
            extraction_metadata=metadata,
        )

        position = 0

        for item in result.transactions:
            position += 1
            draft.rows.append(
                BankImportDraftRow(
                    position=position,
                    booking_date=item.booking_date,
                    value_date=item.value_date,
                    description=item.description,
                    amount=item.amount,
                    original_values=item.to_dict(),
                    flags=[flag.to_dict() for flag in item.flags],
                )
            )

        for item in result.invalid_rows:
            position += 1
            draft.rows.append(
                BankImportDraftRow(
                    position=position,
                    original_values=item.to_dict(),
                    flags=[{
                        "field": "row",
                        "code": item.code,
                        "message": item.message,
                        "severity": "review",
                    }],
                )
            )

        db.add(draft)
        db.flush()

        if previously_confirmed is not None:
            archive_previously_confirmed_pdf(
                db, draft, previously_confirmed, context
            )
        elif auto_import and not result.needs_review:
            try_automatic_bank_import(db, draft, context)

        response = draft_to_dict(draft)

        db.commit()

    except Exception:
        db.rollback()

        if created_file:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass

        raise

    return response


def scoped_drafts(context):
    scope = financial_read_scope(
        context,
        DelegablePermission.DOCUMENTS_VIEW_OWN,
        DelegablePermission.DOCUMENTS_VIEW_ALL,
    )

    query = (
        select(BankImportDraft)
        .join(Document, Document.id == BankImportDraft.document_id)
        .where(
            BankImportDraft.bar_id == context.bar.id,
            Document.bar_id == context.bar.id,
            Document.section == "bank",
            Document.deleted_at.is_(None),
        )
    )

    if scope == "own":
        query = query.where(
            BankImportDraft.created_by_user_id == context.user.id,
            Document.created_by_user_id == context.user.id,
        )

    return query


def get_draft(db, context, draft_id, *, lock=False):
    query = scoped_drafts(context).where(
        BankImportDraft.id == draft_id
    )

    if lock:
        query = query.with_for_update(
            of=BankImportDraft
        ).execution_options(populate_existing=True)

    draft = db.scalar(query)

    if draft is None:
        raise HTTPException(404, "Bozza bancaria non trovata.")

    return draft


@router.get("/drafts")
def list_drafts(
    request: Request,
    status: str = "pending",
    offset: int = 0,
    limit: int = 50,
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    if status not in {
        "pending", "confirmed", "discarded", "failed", "all"
    }:
        raise HTTPException(422, "Stato non valido.")

    if offset < 0 or not 1 <= limit <= 100:
        raise HTTPException(422, "Paginazione non valida.")

    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True,
    )

    query = scoped_drafts(context)

    if status != "all":
        query = query.where(BankImportDraft.status == status)

    drafts = db.scalars(
        query.order_by(BankImportDraft.id.desc())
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
                "completeness": draft.extraction_metadata.get(
                    "completeness"
                ),
                "confirmation_result": public_confirmation_result(draft),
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

    draft = get_draft(db, context, draft_id)
    response = draft_to_dict(draft)

    response["duplicate_candidates"] = (
        duplicate_candidates(db, draft)
        if draft.status == "pending" else {}
    )

    return response


import datetime as dt
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field

from app.models.bank_import_draft import utc_now


class DraftVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)


class DraftRowChange(DraftVersion):
    booking_date: dt.date | None = None
    value_date: dt.date | None = None
    description: str | None = Field(default=None, max_length=4000)
    amount: Decimal | None = Field(
        default=None,
        max_digits=12,
        decimal_places=2,
        allow_inf_nan=False,
    )


class DraftRowUpdate(DraftRowChange):
    confirm_sign: bool = Field(default=False, strict=True)


def editable_draft(request, db, context, draft_id, version):
    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True,
    )

    require_financial_permissions(
        context,
        DelegablePermission.DOCUMENTS_EDIT,
    )

    draft = get_draft(db, context, draft_id, lock=True)

    if draft.status != "pending":
        raise HTTPException(
            409, "La bozza non è più modificabile."
        )

    if draft.version != version:
        raise HTTPException(
            409, "La bozza è stata modificata. Ricarica i dati."
        )

    return draft, context


def get_draft_row(draft, row_id):
    for row in draft.rows:
        if row.id == row_id and not row.is_deleted:
            return row

    raise HTTPException(404, "Movimento non trovato.")


def apply_row_change(row, payload):
    values = payload.model_dump(
        exclude_unset=True,
        exclude={"version", "confirm_sign"},
    )

    for field, value in values.items():
        if field in {"booking_date", "value_date"} and value:
            if not 1990 <= value.year <= 2100:
                raise HTTPException(422, "Data non valida.")

        if field == "description" and value is not None:
            value = value.strip()

            if not value:
                raise HTTPException(
                    422, "La descrizione non può essere vuota."
                )

        setattr(row, field, value)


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
    payload: DraftRowUpdate,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = editable_draft(
        request, db, context, draft_id, payload.version,
    )

    row = get_draft_row(draft, row_id)

    if not payload.model_fields_set - {"version", "confirm_sign"}:
        raise HTTPException(422, "Nessuna modifica indicata.")

    if payload.confirm_sign and (
        "amount" not in payload.model_fields_set
        or payload.amount is None
    ):
        raise HTTPException(
            422, "Indica un importo valido per confermare il segno."
        )

    apply_row_change(row, payload)

    if payload.confirm_sign or (
        "amount" in payload.model_fields_set
        and row.amount is None
    ):
        row.flags = [
            {**flag, "resolved": payload.confirm_sign}
            if flag.get("code") == "segno_non_verificabile"
            else flag
            for flag in (row.flags or [])
        ]

    return save_draft_change(db, draft, row, context)


@router.post("/drafts/{draft_id}/rows", status_code=201)
def add_draft_row(
    draft_id: int,
    payload: DraftRowChange,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = editable_draft(
        request, db, context, draft_id, payload.version,
    )

    if len(draft.rows) >= get_default_limits().max_transactions:
        raise HTTPException(
            422, "Numero massimo di righe raggiunto."
        )

    row = BankImportDraftRow(
        position=max(
            (item.position for item in draft.rows),
            default=0,
        ) + 1,
        original_values={"source": "manual"},
        flags=[],
        is_deleted=False,
    )

    apply_row_change(row, payload)

    if (
        row.booking_date is None
        or not row.description
        or row.amount is None
    ):
        raise HTTPException(
            422, "Inserisci data, descrizione e importo."
        )

    draft.rows.append(row)

    return save_draft_change(db, draft, row, context)


@router.post("/drafts/{draft_id}/rows/{row_id}/delete")
def delete_draft_row(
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

    row = get_draft_row(draft, row_id)
    row.is_deleted = True

    return save_draft_change(db, draft, row, context)


from app.routers.imports import (
    import_bank_transactions,
    extract_counterparty,
)


class DraftConfirmation(DraftVersion):
    review_acknowledged: bool = False
    balance_override_acknowledged: bool = False
    balance_override_reason: str | None = Field(
        default=None,
        max_length=1000,
    )
    force_import_row_ids: list[int] = Field(
        default_factory=list,
        max_length=5000,
    )
    duplicate_candidates_seen: dict[int, int] = Field(
        default_factory=dict,
    )


class DraftDiscard(DraftVersion):
    reason: str = Field(min_length=1, max_length=1000)


def reviewable_draft(request, db, context, draft_id):
    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True,
    )

    require_financial_permissions(
        context,
        DelegablePermission.DOCUMENTS_REVIEW,
    )

    return get_draft(
        db, context, draft_id, lock=True,
    ), context


def check_pending_version(draft, version):
    if draft.status != "pending":
        raise HTTPException(
            409, "La bozza non è più in attesa di revisione."
        )

    if draft.version != version:
        raise HTTPException(
            409, "La bozza è stata modificata. Ricarica i dati."
        )





def archive_previously_confirmed_pdf(db, draft, previous, context):
    from copy import deepcopy

    # Preserve the previously reviewed values, including manual edits.
    draft.rows.clear()
    db.flush()

    for row in previous.rows:
        draft.rows.append(
            BankImportDraftRow(
                position=row.position,
                booking_date=row.booking_date,
                value_date=row.value_date,
                description=row.description,
                amount=row.amount,
                original_values=deepcopy(row.original_values),
                flags=deepcopy(row.flags),
                is_deleted=row.is_deleted,
            )
        )

    draft.extraction_metadata = deepcopy(
        previous.extraction_metadata
    )
    draft.extraction_method = previous.extraction_method

    draft.status = "confirmed"
    draft.confirmed_at = utc_now()
    draft.confirmed_by_user_id = context.user.id
    draft.updated_at = utc_now()
    draft.version += 1

    draft.confirmation_result = {
        "imported_rows": 0,
        "skipped_rows": sum(
            not row.is_deleted for row in previous.rows
        ),
        "previously_confirmed": True,
        "previous_confirmation_draft_id": previous.id,
        "review_acknowledged": False,
        "automatic_import": False,
        "review_balance_check": review_balance_check(draft),
        "balance_override": None,
        "force_import_row_ids": [],
        "duplicate_candidates_seen": {},
    }

    draft.document.status = "Elaborato"
    draft.document.result = "Estratto conto già acquisito"
    draft.document.month = previous.document.month

    db.flush()


def try_automatic_bank_import(db, draft, context):
    balance_check = review_balance_check(draft)

    if not balance_check["calculation_complete"]:
        return False

    if any(
        balance_check[key] == "mismatch"
        for key in ("status", "totals_status", "running_balance_status")
    ) or balance_check["unresolved_original_running_balance"]:
        return False

    rows = []

    for row in draft.rows:
        if row.is_deleted:
            continue

        description = (row.description or "").strip()

        if (
            row.booking_date is None
            or not 1990 <= row.booking_date.year <= 2100
            or not description
            or len(description) > 4000
            or row.amount is None
            or not row.amount.is_finite()
            or abs(row.amount) >= Decimal("10000000000")
            or row.amount != row.amount.quantize(Decimal("0.01"))
            or len(extract_counterparty(description)) > 255
            or any(
                flag.get("severity") == "review"
                for flag in row.flags
            )
        ):
            return False

        rows.append((
            row.booking_date,
            description,
            row.amount,
        ))

    if not rows:
        return False

    finalize_bank_import(
        db, draft, context, rows, set(),
        balance_check, [], "",
        set(), duplicate_candidates(db, draft),
        automatic=True,
    )

    return True


def finalize_bank_import(
    db, draft, context, rows, force_import_indices,
    balance_check, anomalies, override_reason,
    forced_ids, candidates, *, automatic=False,
):
    result = import_bank_transactions(
        rows,
        db,
        draft.document_id,
        context.bar.id,
        force_import_indices=force_import_indices,
    )

    draft.status = "confirmed"
    draft.confirmed_at = utc_now()
    draft.confirmed_by_user_id = context.user.id
    draft.confirmation_result = {
        **result,
        "review_acknowledged": not automatic,
        "automatic_import": automatic,
        "review_balance_check": balance_check,
        "balance_override": (
            {
                "acknowledged": True,
                "reason": override_reason,
                "anomalies": anomalies,
                "authorized_by_user_id": context.user.id,
                "authorized_at": draft.confirmed_at.isoformat(),
            }
            if anomalies else None
        ),
        "force_import_row_ids": sorted(forced_ids),
        "duplicate_candidates_seen": {
            str(key): value
            for key, value in candidates.items()
        },
    }
    draft.version += 1
    draft.updated_at = utc_now()

    draft.document.status = "Elaborato"
    draft.document.result = (
        "Estratto conto importato automaticamente"
        if automatic else "Estratto conto verificato"
    )

    months = {
        date.strftime("%Y-%m")
        for date, _, _ in rows
    }

    if len(months) == 1:
        draft.document.month = months.pop()

    db.flush()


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
        request, db, context, draft_id,
    )

    if draft.status == "confirmed":
        return draft_to_dict(draft)

    check_pending_version(draft, payload.version)

    if not payload.review_acknowledged:
        raise HTTPException(
            422, "Conferma di aver verificato il documento."
        )

    if draft.extraction_metadata.get("requires_ocr"):
        raise HTTPException(
            409,
            "Il documento contiene pagine che richiedono OCR."
        )

    candidates = duplicate_candidates(db, draft)

    if payload.duplicate_candidates_seen != candidates:
        raise HTTPException(
            409,
            detail={
                "code": "duplicate_candidates_changed",
                "message": (
                    "Verifica nuovamente i movimenti "
                    "potenzialmente duplicati."
                ),
            },
        )

    forced_ids = set(payload.force_import_row_ids)

    if not forced_ids.issubset(candidates):
        raise HTTPException(
            422, "Selezione dei duplicati non valida."
        )

    rows = []
    force_import_indices = set()

    for row in draft.rows:
        if row.is_deleted:
            continue

        description = (row.description or "").strip()

        if (
            row.booking_date is None
            or not 1990 <= row.booking_date.year <= 2100
            or not description
            or len(description) > 4000
            or row.amount is None
            or not row.amount.is_finite()
            or abs(row.amount) >= Decimal("10000000000")
            or row.amount != row.amount.quantize(Decimal("0.01"))
            or len(extract_counterparty(description)) > 255
        ):
            raise HTTPException(
                422,
                f"Verifica i dati del movimento {row.position}."
            )

        if any(
            flag.get("code") == "segno_non_verificabile"
            and not flag.get("resolved")
            for flag in (row.flags or [])
        ):
            raise HTTPException(
                422,
                f"Indica se il movimento {row.position} è un'entrata o un'uscita."
            )

        if row.id in forced_ids:
            force_import_indices.add(len(rows))

        rows.append((
            row.booking_date,
            description,
            row.amount,
        ))

    if not rows:
        raise HTTPException(
            422, "Non ci sono movimenti validi da importare."
        )

    balance_check = review_balance_check(draft)

    anomalies = [
        key for key in (
            "status",
            "totals_status",
            "running_balance_status",
        )
        if balance_check[key] == "mismatch"
    ]

    if balance_check["unresolved_original_running_balance"]:
        anomalies.append("unresolved_original_running_balance")

    override_reason = (
        payload.balance_override_reason or ""
    ).strip()

    if anomalies:
        if not payload.balance_override_acknowledged or not override_reason:
            raise HTTPException(
                422,
                detail={
                    "code": "balance_override_required",
                    "message": (
                        "La quadratura presenta anomalie. "
                        "Correggi i movimenti oppure conferma "
                        "esplicitamente indicando una motivazione."
                    ),
                    "anomalies": anomalies,
                    "review_balance_check": balance_check,
                },
            )
    elif payload.balance_override_acknowledged or override_reason:
        raise HTTPException(
            422,
            "Non è presente alcuna anomalia di quadratura da autorizzare.",
        )

    try:
        finalize_bank_import(
            db, draft, context, rows, force_import_indices,
            balance_check, anomalies, override_reason,
            forced_ids, candidates,
        )
        response = draft_to_dict(draft)
        db.commit()

    except Exception:
        db.rollback()
        raise

    return response


@router.post("/drafts/{draft_id}/discard")
def discard_draft(
    draft_id: int,
    payload: DraftDiscard,
    request: Request,
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(get_active_bar_context),
    db: Session = Depends(get_db),
):
    draft, context = reviewable_draft(
        request, db, context, draft_id,
    )

    check_pending_version(draft, payload.version)

    reason = payload.reason.strip()

    if not reason:
        raise HTTPException(
            422, "Indica il motivo dello scarto."
        )

    try:
        draft.status = "discarded"
        draft.discarded_at = utc_now()
        draft.discarded_by_user_id = context.user.id
        draft.discard_reason = reason
        draft.version += 1
        draft.updated_at = utc_now()

        draft.document.status = "Scartato"
        draft.document.result = "Estratto conto scartato"

        db.flush()
        response = draft_to_dict(draft)
        db.commit()

    except Exception:
        db.rollback()
        raise

    return response
