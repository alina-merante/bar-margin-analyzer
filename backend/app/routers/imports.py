import csv
from collections import Counter
import datetime as dt
import os
import re
from decimal import Decimal
from io import StringIO
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import require_session_csrf
from app.bar_context import (
    BarContext,
    BarPermission,
    revalidate_active_bar_context,
    require_bar_permission,
)
from app.permissions import DelegablePermission
from app.bar_context import require_financial_permissions
from app.database import get_db
from app.models import (
    AuthSession,
    CategoryRule,
    Document,
    ExpenseCategory,
    Product,
    SaleLine,
    Transaction,
)
from app.models.bank_import_draft import BankImportDraft
from app.routers.documents import create_bank_document
from app.services import bank_excel
from app.services.sales_import_confirmation import legacy_conflicting_dates

router = APIRouter(prefix="/imports", tags=["imports"])
operational_context = require_bar_permission(BarPermission.OPERATE)


@router.post("/pos-csv")
def import_pos_csv(
    request: Request,
    file: UploadFile = File(...),
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(operational_context),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Please upload a CSV file")

    content = file.file.read().decode("utf-8-sig")
    reader = csv.DictReader(StringIO(content))
    expected_fields = {"date", "product", "qty", "total"}

    if not reader.fieldnames or set(reader.fieldnames) != expected_fields:
        raise HTTPException(
            status_code=400,
            detail="CSV must contain exactly these headers: date, product, qty, total",
        )

    parsed_rows = []

    for idx, row in enumerate(reader, start=2):
        try:
            sale_date = dt.date.fromisoformat(row["date"].strip())
            product_name = row["product"].strip()
            qty = Decimal(row["qty"].strip())
            total = Decimal(row["total"].strip())
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid row at line {idx}: {exc}") from exc

        if not product_name:
            raise HTTPException(status_code=400, detail=f"Product is required at line {idx}")

        parsed_rows.append((sale_date, product_name, qty, total))

    context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True
    )
    operational_context(context)

    conflicts = legacy_conflicting_dates(
        db, context.bar.id, [row[0] for row in parsed_rows]
    )

    if conflicts:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "plu_sales_conflict",
                "message": "Vendite sovrapposte a report PLU già confermati.",
                "dates": [day.isoformat() for day in conflicts],
            },
        )

    imported_rows = 0

    for sale_date, product_name, qty, total in parsed_rows:
        product = db.scalar(
            select(Product).where(
                Product.name == product_name,
                Product.bar_id == context.bar.id,
            )
        )
        if product is None:
            product = Product(name=product_name, bar_id=context.bar.id)
            db.add(product)
            db.flush()

        db.add(
            SaleLine(
                bar_id=context.bar.id,
                date=sale_date,
                product_id=product.id,
                qty=qty,
                total=total,
            )
        )
        imported_rows += 1

    current_context = revalidate_active_bar_context(
        request, db, context.bar.id, lock=True
    )
    operational_context(current_context)
    db.commit()
    return {"imported_rows": imported_rows}


def extract_counterparty(description: str) -> str:
    cleaned = " ".join(description.split())

    for separator in [" - ", " / ", " | "]:
        if separator in cleaned:
            candidate = cleaned.split(separator, 1)[1].strip()
            if candidate:
                cleaned = candidate
                break

    prefix_pattern = re.compile(
        r"^(card purchase|card payment|pos|sepa transfer|bank transfer|payment to|transfer to)\s+",
        flags=re.IGNORECASE,
    )
    cleaned = prefix_pattern.sub("", cleaned)
    cleaned = re.sub(r"\b(ref|id|trx|transaction)\b[:#\-\s]*\w+", "", cleaned, flags=re.IGNORECASE)
    cleaned = " ".join(cleaned.split()).strip("-_")

    return cleaned if cleaned else description.strip()


@router.post("/bank-csv")
def import_bank_csv(
    request: Request,
    file: UploadFile = File(...),
    _auth_session: AuthSession = Depends(require_session_csrf),
    context: BarContext = Depends(operational_context),
    db: Session = Depends(get_db),
    document_id: Annotated[int | None, Form()] = None,
    month: Annotated[str | None, Form()] = None,
) -> dict[str, int]:
    require_financial_permissions(
        context, DelegablePermission.DOCUMENTS_UPLOAD
    )

    extension = file.filename.rsplit(".", 1)[-1].lower() if file.filename and "." in file.filename else ""
    if extension not in {"csv", *bank_excel.EXCEL_EXTENSIONS}:
        raise HTTPException(status_code=400, detail="Please upload a CSV or Excel file")

    created_paths: list[str] = []

    try:
        if document_id is not None:
            if month:
                raise HTTPException(
                    status_code=400,
                    detail="month cannot be combined with document_id",
                )
            document = db.scalar(
                select(Document).where(
                    Document.id == document_id,
                    Document.bar_id == context.bar.id,
                    Document.section == "bank",
                    Document.deleted_at.is_(None),
                )
            )
            if document is None:
                raise HTTPException(status_code=404, detail="bank document not found")

        if extension == "csv":
            content = file.file.read()
        else:
            content = file.file.read(bank_excel.MAX_EXCEL_BYTES + 1)
        rows = parse_bank_file(file.filename, content)

        current_context = revalidate_active_bar_context(
            request, db, context.bar.id, lock=True
        )
        operational_context(current_context)
        require_financial_permissions(
            current_context, DelegablePermission.DOCUMENTS_UPLOAD
        )

        if document_id is not None:
            linked_draft = db.scalar(
                select(BankImportDraft.id).where(
                    BankImportDraft.document_id == document_id
                )
            )

            if linked_draft is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Il documento è associato a una bozza bancaria. "
                        "Utilizza la procedura di revisione dedicata."
                    ),
                )

        if month:
            document, created_paths = create_bank_document(
                file.filename,
                content,
                month,
                db,
                context.bar.id,
                created_by_user_id=current_context.user.id,
                rows=rows,
            )
            document_id = document.id

        result = import_bank_transactions(
            rows,
            db,
            document_id,
            context.bar.id,
        )
        db.commit()
        return result
    except Exception:
        db.rollback()
        for path in created_paths:
            if os.path.exists(path):
                os.remove(path)
        raise


def parse_bank_file(filename: str, content: bytes) -> list[tuple[dt.date, str, Decimal]]:
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in bank_excel.EXCEL_EXTENSIONS:
        return parse_bank_csv(filename, content)

    try:
        return bank_excel.parse_bank_excel(extension, content)
    except bank_excel.BankExcelError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def parse_bank_csv(filename: str, content: bytes) -> list[tuple[dt.date, str, Decimal]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded") from exc

    reader = csv.DictReader(StringIO(text))
    required_headers = {"date", "description", "amount"}

    if not reader.fieldnames or not required_headers.issubset({name.strip() for name in reader.fieldnames}):
        raise HTTPException(
            status_code=400,
            detail="CSV must contain required headers: date, description, amount",
        )

    rows = []
    for idx, row in enumerate(reader, start=2):
        try:
            date = dt.date.fromisoformat(row["date"].strip())
            description = row["description"].strip()
            amount = Decimal(row["amount"].strip())
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid row at line {idx}: {exc}") from exc

        if not description:
            raise HTTPException(status_code=400, detail=f"description is required at line {idx}")
        rows.append((date, description, amount))

    return rows


def import_bank_transactions(
    rows: list[tuple[dt.date, str, Decimal]],
    db: Session,
    document_id: int | None,
    bar_id: int,
    *,
    force_import_indices: set[int] | None = None,
) -> dict[str, int]:
    if document_id is not None:
        document_exists = db.scalar(
            select(Document.id).where(
                Document.id == document_id,
                Document.bar_id == bar_id,
                Document.section == "bank",
                Document.deleted_at.is_(None),
            )
        )
        if document_exists is None:
            raise HTTPException(status_code=404, detail="bank document not found")

    rules = db.scalars(
        select(CategoryRule)
        .join(ExpenseCategory, ExpenseCategory.id == CategoryRule.category_id)
        .where(
            CategoryRule.bar_id == bar_id,
            ExpenseCategory.bar_id == bar_id,
        )
        .order_by(CategoryRule.id.asc())
    ).all()
    imported_rows = 0
    skipped_rows = 0

    existing_counts = {}
    seen_counts = Counter()

    force_import_indices = force_import_indices or set()

    for index, (date, description, amount) in enumerate(rows):
        category_id = None
        lower_description = description.lower()
        for rule in rules:
            if rule.keyword.lower() in lower_description:
                category_id = rule.category_id
                break

        counterparty = extract_counterparty(description)
        key = (date, description, amount, counterparty)

        if key not in existing_counts:
            existing_counts[key] = db.scalar(
                select(func.count(Transaction.id)).where(
                    Transaction.bar_id == bar_id,
                    Transaction.date == date,
                    Transaction.description == description,
                    Transaction.amount == amount,
                    Transaction.counterparty == counterparty,
                )
            )

        if index not in force_import_indices:
            seen_counts[key] += 1

            if seen_counts[key] <= existing_counts[key]:
                skipped_rows += 1
                continue

        db.add(
            Transaction(
                bar_id=bar_id,
                date=date,
                description=description,
                amount=amount,
                counterparty=counterparty,
                document_id=document_id,
                category_id=category_id,
            )
        )
        imported_rows += 1

    return {"imported_rows": imported_rows, "skipped_rows": skipped_rows}
