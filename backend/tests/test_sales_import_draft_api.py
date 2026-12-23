from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import (
    Bar,
    Document,
    MembershipRole,
    SalesImportDraft,
    SalesImportDraftRow,
    User,
    UserBarMembership,
)
from app.routers import sales_imports

from bank_pdf_support import generate_pdfs, text
from test_bank_import_draft_api import create_staff, staff_login
from test_documents_cash_month import (
    ALLOWED_ORIGIN,
    authenticated_bank_import_environment,
)
from test_operational_tenant_scope import select_bar


BASE = "/sales-imports/drafts"
CSV_HEADER = "Prodotto;Codice PLU;Quantità;Totale"
CSV_BODY = (
    "Caffè;101;2,5000;12,50\n"
    "Brioche;;3;\n"
    "Caffè;101;2,5000;12,50\n"
)


@pytest.fixture
def env(authenticated_bank_import_environment, tmp_path, monkeypatch):
    client, factory, csrf, bar_id = authenticated_bank_import_environment

    client.app.include_router(sales_imports.router)

    directory = tmp_path / "plu-uploads"
    directory.mkdir()

    monkeypatch.setattr(sales_imports.config, "ensure_upload_dirs", lambda: None)
    monkeypatch.setattr(
        sales_imports.config,
        "get_document_path",
        lambda filename: str(directory / filename),
    )
    monkeypatch.setattr(
        sales_imports.config,
        "get_document_url",
        lambda filename: f"/uploads/documents/{filename}",
    )

    headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": csrf}

    return client, factory, headers, bar_id, directory


@pytest.fixture
def protected_env(env, monkeypatch):
    from app.routers import upload_files

    client, _, _, _, directory = env

    client.app.include_router(upload_files.router)
    monkeypatch.setattr(
        upload_files.config,
        "UPLOAD_DOCUMENTS_DIR",
        str(directory),
    )

    return env


@pytest.fixture
def native_pdf(tmp_path):
    def page(*lines):
        items = [text(x, y, value) for y, cells in lines for x, value in cells]
        return {"width": 595, "height": 842, "items": items}

    header = (150, [(40, "Prodotto"), (300, "Quantità"), (460, "Totale")])
    rows = [
        (170, [(40, "Caffè"), (300, "2,5"), (460, "12,50")]),
        (185, [(40, "Brioche"), (300, "3"), (460, "9,00")]),
        (200, [(40, "Caffè"), (300, "2,5"), (460, "12,50")]),
        (240, [(40, "Totale"), (460, "21,50")]),
    ]

    return generate_pdfs(
        {"report.pdf": [page(header, *rows)]},
        tmp_path / "pdf-fixtures",
    )["report.pdf"]


def csv_bytes(body=CSV_BODY, header=CSV_HEADER):
    return f"{header}\n{body}".encode("utf-8")


def upload(env, content, filename="vendite.csv", month="2026-07", **data):
    client, _, headers, _, _ = env
    mime = "application/pdf" if filename.endswith(".pdf") else "text/csv"

    return client.post(
        f"{BASE}",
        headers=headers,
        files={"file": (filename, content, mime)},
        data={"month": month, **data},
    )


def create_draft(env, content, filename="vendite.csv"):
    response = upload(env, content, filename)
    assert response.status_code == 201, response.text
    return response.json()


def draft_count(env):
    _, factory, _, bar_id, _ = env

    with factory() as db:
        return db.scalar(
            select(func.count(SalesImportDraft.id)).where(
                SalesImportDraft.bar_id == bar_id
            )
        )


def stored_files(env):
    _, _, _, _, directory = env
    return sorted(path.name for path in directory.iterdir())


def test_csv_upload_keeps_fractional_quantities_nullable_totals_and_duplicate_rows(env):
    draft = create_draft(env, csv_bytes())

    assert draft["status"] == "pending"
    assert draft["extraction_method"] == "csv"
    assert draft["extraction_status"] == "review_required"
    assert draft["document"]["month"] == "2026-07"

    rows = draft["rows"]
    assert [row["position"] for row in rows] == [1, 2, 3]
    assert Decimal(rows[0]["quantity"]) == Decimal("2.5")
    assert rows[0]["total"] is not None
    assert rows[1]["total"] is None
    assert rows[1]["plu_code"] is None
    assert rows[0]["product_name"] == rows[2]["product_name"] == "Caffè"
    assert rows[0]["original_values"]["raw"] is not None


def test_stored_original_is_protected_and_listed_for_bar(protected_env):
    client, _, _, _, _ = protected_env
    content = csv_bytes()

    draft = create_draft(protected_env, content)
    response = client.get(draft["document"]["file_url"])

    assert response.status_code == 200, response.text
    assert response.content == content
    assert "no-store" in response.headers["cache-control"]

    listing = client.get(BASE, params={"status": "pending"})
    assert listing.status_code == 200
    assert listing.json()["items"][0]["id"] == draft["id"]


def test_native_pdf_upload_records_page_and_keeps_summary_out_of_rows(env, native_pdf):
    draft = create_draft(env, native_pdf, filename="report.pdf")

    assert draft["extraction_method"] == "pdf_text"
    assert draft["extraction_status"] in {"complete", "review_required"}
    assert draft["extraction_metadata"]["page_count"] == 1

    assert all(row["source_page"] == 1 for row in draft["rows"])
    product_rows = [row for row in draft["rows"] if row["product_name"] == "Caffè"]
    assert len(product_rows) == 2
    assert all(Decimal(row["quantity"]) == Decimal("2.5") for row in product_rows)
    assert all(row["product_name"] != "Totale" for row in draft["rows"])
    assert all(row["granularity"] is None for row in draft["rows"])


@pytest.mark.parametrize("filename, content, status", [
    ("vendite.doc", b"x", 415),
    ("vendite.csv", b"Prodotto;Quantita;Totale\x00\n", 415),
    ("vendite.pdf", b"non e' un pdf", 415),
    ("foto.png", b"\xff\xd8\xff not png", 415),
    ("vendite.csv", b"", 400),
])
def test_rejects_unsupported_or_invalid_content(env, filename, content, status):
    response = upload(env, content, filename)

    assert response.status_code == status, response.text
    assert draft_count(env) == 0
    assert stored_files(env) == []


def test_rejects_oversized_spreadsheet(env):
    content = csv_bytes() + b"x" * (5 * 1024 * 1024)

    response = upload(env, content)

    assert response.status_code == 413, response.text
    assert draft_count(env) == 0


def test_rejects_invalid_month_and_date_order(env):
    response = upload(env, csv_bytes(), month="2026-13")
    assert response.status_code == 422, response.text

    response = upload(env, csv_bytes(), date_order="ymd")
    assert response.status_code == 422, response.text

    assert draft_count(env) == 0


def test_same_file_is_rejected_while_pending(env):
    create_draft(env, csv_bytes())

    response = upload(env, csv_bytes(), filename="altro-nome.csv")

    assert response.status_code == 409, response.text
    assert draft_count(env) == 1


def test_confirmed_source_blocks_reupload_even_after_document_deleted(env):
    client, factory, headers, _, _ = env
    draft = create_draft(env, csv_bytes())

    with factory() as db:
        row = db.get(SalesImportDraft, draft["id"])
        row.status = "confirmed"
        row.confirmed_at = row.created_at
        row.document_deleted_at = row.created_at
        db.commit()

    response = upload(env, csv_bytes())

    assert response.status_code == 409, response.text


def test_pending_draft_document_cannot_be_deleted(env):
    client, _, headers, _, _ = env
    draft = create_draft(env, csv_bytes())

    response = client.delete(
        f"/documents/{draft['document']['id']}",
        headers=headers,
    )

    assert response.status_code == 409, response.text
    assert "PLU" in response.json()["detail"]


def test_draft_is_hidden_from_other_bar(env):
    client, factory, headers, bar_id, _ = env
    draft = create_draft(env, csv_bytes())

    with factory() as db:
        owner = db.scalar(select(User).where(User.email == "bank-import@example.test"))
        second_bar = Bar(name="Second PLU bar")
        db.add(second_bar)
        db.flush()
        db.add(UserBarMembership(
            user_id=owner.id,
            bar_id=second_bar.id,
            role=MembershipRole.owner,
        ))
        second_bar_id = second_bar.id
        db.commit()

    csrf = headers["X-CSRF-Token"]
    assert select_bar(client, second_bar_id, csrf).status_code == 200

    assert client.get(BASE).json()["items"] == []
    assert client.get(f"{BASE}/{draft['id']}").status_code == 404

    assert select_bar(client, bar_id, csrf).status_code == 200
    assert client.get(f"{BASE}/{draft['id']}").status_code == 200


@pytest.mark.parametrize("permissions, read_status, upload_status", [
    ([], 403, 403),
    (["documents.view_all"], 200, 403),
    (["documents.upload"], 403, 403),
    (["documents.view_all", "documents.upload"], 200, 201),
])
def test_permissions_for_upload_and_read(env, permissions, read_status, upload_status):
    draft = create_draft(env, csv_bytes())
    create_staff(env, permissions)
    staff = staff_login(env)

    assert staff[0].get(BASE).status_code == read_status
    assert staff[0].get(f"{BASE}/{draft['id']}").status_code == read_status

    response = upload(staff, csv_bytes(body="Tè;5;1;4,00\n"), filename="nuovo.csv")
    assert response.status_code == upload_status, response.text


def test_rollback_removes_draft_and_stored_file_on_failure(env, monkeypatch):
    client, factory, _, _, _ = env

    def fail(*_args, **_kwargs):
        raise RuntimeError("errore simulato")

    monkeypatch.setattr(sales_imports, "draft_to_dict", fail)

    with pytest.raises(RuntimeError):
        upload(env, csv_bytes())

    assert draft_count(env) == 0
    assert stored_files(env) == []

    with factory() as db:
        assert db.scalar(select(func.count(Document.id))) == 0
        assert db.scalar(select(func.count(SalesImportDraftRow.id))) == 0


def test_anonymous_requests_are_rejected(env):
    from fastapi.testclient import TestClient

    client, _, _, _, _ = env
    draft = create_draft(env, csv_bytes())

    with TestClient(client.app) as anonymous:
        assert anonymous.get(BASE).status_code == 401
        assert anonymous.get(f"{BASE}/{draft['id']}").status_code == 401
