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
# Il totale con tre decimali è un'anomalia reale del parser sulla riga Brioche.
ANOMALY_CSV_BODY = "Caffè;101;2,5000;12,50\nBrioche;;3;12,345\n"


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
    assert draft["extraction_status"] == "complete"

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

    # Lo stesso file deve essere importabile da un bar differente.
    response = upload(env, csv_bytes())
    assert response.status_code == 201, response.text
    second_draft_id = response.json()["id"]
    assert second_draft_id != draft["id"]

    with factory() as db:
        assert db.get(SalesImportDraft, draft["id"]).bar_id == bar_id
        assert db.get(SalesImportDraft, second_draft_id).bar_id == second_bar_id

    assert select_bar(client, bar_id, csrf).status_code == 200
    assert client.get(f"{BASE}/{draft['id']}").status_code == 200
    assert client.get(f"{BASE}/{second_draft_id}").status_code == 404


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


def first_draft(env, content=None):
    return create_draft(env, content or csv_bytes())


def row_url(draft, index=0):
    return f"{BASE}/{draft['id']}/rows/{draft['rows'][index]['id']}"


def patch_row(env, draft, version, index=0, **body):
    client, _, headers, _, _ = env
    return client.patch(
        row_url(draft, index),
        headers=headers,
        json={"version": version, **body},
    )


def seed_flags(env, draft, flags, index=0):
    _, factory, _, _, _ = env

    with factory() as db:
        row = db.get(SalesImportDraftRow, draft["rows"][index]["id"])
        row.flags = flags
        db.commit()


def seed_extraction(env, draft, status, ocr_pages):
    _, factory, _, _, _ = env

    with factory() as db:
        stored = db.get(SalesImportDraft, draft["id"])
        stored.extraction_status = status
        stored.extraction_metadata = {
            **stored.extraction_metadata,
            "ocr_pages": ocr_pages,
        }
        db.commit()


DUPLICATE_FLAG = {
    "field": "row",
    "code": "duplicate_row",
    "message": "Riga duplicata",
    "severity": "review",
}


def test_field_edits_keep_extracted_values_and_quantity_precision(env):
    draft = first_draft(env)
    original = draft["rows"][0]

    response = patch_row(
        env, draft, 1,
        product_name="Caffè lungo",
        plu_code="201",
        quantity="3.1234",
        total="14.00",
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"] == 2

    edited = body["rows"][0]
    assert edited["product_name"] == "Caffè lungo"
    assert edited["plu_code"] == "201"
    assert Decimal(edited["quantity"]) == Decimal("3.1234")
    assert Decimal(edited["total"]) == Decimal("14.00")

    snapshot = edited["original_values"]["extracted_fields"]
    assert snapshot["product_name"] == "Caffè"
    assert snapshot["plu_code"] == "101"
    assert Decimal(snapshot["quantity"]) == Decimal("2.5")
    assert Decimal(snapshot["total"]) == Decimal("12.50")
    assert edited["original_values"]["raw"] == original["original_values"]["raw"]

    second = patch_row(env, body, 2, quantity="4")

    assert second.status_code == 200, second.text
    kept = second.json()["rows"][0]["original_values"]["extracted_fields"]
    assert kept == snapshot
    assert Decimal(second.json()["rows"][0]["quantity"]) == Decimal("4")


def test_quantity_rejects_more_than_four_decimals(env):
    draft = first_draft(env)

    response = patch_row(env, draft, 1, quantity="1.00001")

    assert response.status_code == 422, response.text
    assert draft_count(env) == 1

    current = env[0].get(f"{BASE}/{draft['id']}").json()
    assert current["version"] == 1
    assert Decimal(current["rows"][0]["quantity"]) == Decimal("2.5")


def test_missing_revenue_stays_null_and_required_fields_are_validated(env):
    draft = first_draft(env)

    response = patch_row(env, draft, 1, total=None)

    assert response.status_code == 200, response.text
    edited = response.json()["rows"][0]
    assert edited["total"] is None
    assert Decimal(edited["original_values"]["extracted_fields"]["total"]) == Decimal("12.50")

    for body in (
        {"product_name": None},
        {"product_name": "   "},
        {"quantity": None},
        {"quantity": "-1"},
        {"unknown": "x"},
    ):
        version = response.json()["version"]
        rejected = patch_row(env, draft, version, **body)
        assert rejected.status_code == 422, (body, rejected.text)

    assert env[0].get(f"{BASE}/{draft['id']}").json()["version"] == 2


def test_period_rows_never_receive_an_invented_daily_date(env):
    draft = first_draft(env)

    period = patch_row(
        env, draft, 1,
        period_start="2026-07-01",
        period_end="2026-07-31",
    )
    assert period.status_code == 200, period.text
    row = period.json()["rows"][0]
    assert row["granularity"] == "period"
    assert row["sale_date"] is None
    assert row["period_start"] == "2026-07-01"

    mixed = patch_row(env, period.json(), 2, sale_date="2026-07-05")
    assert mixed.status_code == 422, mixed.text

    half = patch_row(env, period.json(), 2, period_start=None)
    assert half.status_code == 422, half.text

    day = patch_row(
        env, period.json(), 2,
        sale_date="2026-07-05",
        period_start=None,
        period_end=None,
    )
    assert day.status_code == 200, day.text
    assert day.json()["rows"][0]["granularity"] == "day"
    assert day.json()["rows"][0]["period_start"] is None

    out_of_range = patch_row(env, day.json(), 3, sale_date="1989-12-31")
    assert out_of_range.status_code == 422, out_of_range.text


def test_stale_or_concurrent_versions_are_rejected(env):
    draft = first_draft(env)

    first = patch_row(env, draft, 1, product_name="Primo")
    assert first.status_code == 200, first.text

    stale = patch_row(env, draft, 1, product_name="Secondo")
    assert stale.status_code == 409, stale.text

    current = env[0].get(f"{BASE}/{draft['id']}").json()
    assert current["rows"][0]["product_name"] == "Primo"
    assert current["version"] == 2


def test_manual_rows_require_name_quantity_and_scope(env):
    client, _, headers, _, _ = env
    draft = first_draft(env)
    url = f"{BASE}/{draft['id']}/rows"

    for body in (
        {"version": 1, "quantity": "1", "sale_date": "2026-07-02"},
        {"version": 1, "product_name": "Vino", "sale_date": "2026-07-02"},
        {"version": 1, "product_name": "Vino", "quantity": "1"},
    ):
        response = client.post(url, headers=headers, json=body)
        assert response.status_code == 422, (body, response.text)

    response = client.post(url, headers=headers, json={
        "version": 1,
        "product_name": "Vino",
        "quantity": "1.5",
        "sale_date": "2026-07-02",
    })

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["version"] == 2
    assert len(body["rows"]) == 4

    manual = body["rows"][-1]
    assert manual["position"] == 4
    assert manual["total"] is None
    assert manual["original_values"] == {"source": "manual"}
    assert manual["granularity"] == "day"


def test_exclude_and_restore_rows(env):
    draft = first_draft(env)

    excluded = env[0].post(
        f"{row_url(draft)}/exclude",
        headers=env[2],
        json={"version": 1},
    )
    assert excluded.status_code == 200, excluded.text
    assert excluded.json()["rows"][0]["is_deleted"] is True
    assert excluded.json()["version"] == 2

    again = env[0].post(
        f"{row_url(draft)}/exclude",
        headers=env[2],
        json={"version": 2},
    )
    assert again.status_code == 409, again.text

    edit_excluded = patch_row(env, excluded.json(), 2, product_name="X")
    assert edit_excluded.status_code == 409, edit_excluded.text

    restored = env[0].post(
        f"{row_url(draft)}/restore",
        headers=env[2],
        json={"version": 2},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["rows"][0]["is_deleted"] is False

    active_again = env[0].post(
        f"{row_url(draft)}/restore",
        headers=env[2],
        json={"version": 3},
    )
    assert active_again.status_code == 409, active_again.text

    stale = env[0].post(
        f"{row_url(draft)}/exclude",
        headers=env[2],
        json={"version": 1},
    )
    assert stale.status_code == 409, stale.text


def test_flag_resolution_is_explicit_and_clears_review_count(env):
    client, _, headers, _, _ = env
    draft = first_draft(env, csv_bytes(ANOMALY_CSV_BODY))
    # La riga Brioche ha un totale con tre decimali: il parser la segnala come anomalia reale.
    assert draft["rows"][1]["flags"][0]["message"] == "totale: formato ambiguo: possibili migliaia o decimali"
    seed_flags(env, draft, [dict(DUPLICATE_FLAG)])

    summary = client.get(f"{BASE}/{draft['id']}").json()["review"]
    assert summary["unresolved_anomaly_count"] == 2
    assert summary["blocking_reasons"] == ["unresolved_anomalies"]

    url = f"{row_url(draft)}/flags/resolve"

    unknown = client.post(url, headers=headers, json={
        "version": 1, "codes": ["missing_code"],
    })
    assert unknown.status_code == 422, unknown.text

    resolved = client.post(url, headers=headers, json={
        "version": 1,
        "codes": ["duplicate_row"],
        "note": "Vendita reale, non duplicata",
    })
    assert resolved.status_code == 200, resolved.text
    body = resolved.json()
    flag = body["rows"][0]["flags"][0]
    assert flag["resolved"] is True
    assert flag["resolution_note"] == "Vendita reale, non duplicata"
    assert flag["resolved_by_user_id"] is not None
    # L'anomalia della riga Brioche resta aperta e continua a bloccare la bozza.
    assert body["rows"][1]["flags"][0].get("resolved") is None
    assert body["review"]["unresolved_anomaly_count"] == 1
    assert body["review"]["blocking_reasons"] == ["unresolved_anomalies"]

    again = client.post(url, headers=headers, json={
        "version": 2, "codes": ["duplicate_row"],
    })
    assert again.status_code == 422, again.text


def test_missing_ocr_pages_are_not_hidden_by_row_review(env):
    client, _, headers, _, _ = env
    draft = first_draft(env, csv_bytes(ANOMALY_CSV_BODY))
    seed_flags(env, draft, [dict(DUPLICATE_FLAG)])
    seed_extraction(env, draft, "partial", [2])

    resolved = client.post(f"{row_url(draft)}/flags/resolve", headers=headers, json={
        "version": 1, "codes": ["duplicate_row"],
    })
    assert resolved.status_code == 200, resolved.text

    edited = patch_row(env, resolved.json(), 2, product_name="Caffè corretto")
    assert edited.status_code == 200, edited.text

    body = edited.json()
    assert body["extraction_status"] == "partial"
    assert body["review"]["ocr_pages_missing"] is True
    assert body["review"]["ocr_pages"] == [2]
    # La riga Brioche ha ancora la sua anomalia aperta: il blocco OCR non deve sparire.
    assert body["review"]["unresolved_anomaly_count"] == 1
    assert body["review"]["blocking_reasons"] == ["ocr_pages_missing", "unresolved_anomalies"]


def test_cancel_requires_reason_then_blocks_edits_and_releases_source(env):
    client, factory, headers, _, _ = env
    draft = first_draft(env)
    url = f"{BASE}/{draft['id']}/discard"

    blank = client.post(url, headers=headers, json={"version": 1, "reason": "   "})
    assert blank.status_code == 422, blank.text

    cancelled = client.post(url, headers=headers, json={
        "version": 1, "reason": "Report duplicato",
    })
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert body["status"] == "discarded"
    assert body["version"] == 2

    with factory() as db:
        stored = db.get(SalesImportDraft, draft["id"])
        assert stored.discard_reason == "Report duplicato"
        assert stored.discarded_by_user_id is not None
        assert db.get(Document, draft["document"]["id"]).status == "Scartato"

    edit = patch_row(env, body, 2, product_name="Tardivo")
    assert edit.status_code == 409, edit.text

    twice = client.post(url, headers=headers, json={"version": 2, "reason": "x"})
    assert twice.status_code == 409, twice.text

    reupload = upload(env, csv_bytes())
    assert reupload.status_code == 201, reupload.text


@pytest.mark.parametrize("permissions, action, status", [
    ([], "patch", 403),
    ([], "resolve", 403),
    ([], "discard", 403),
    (["documents.view_all"], "patch", 403),
    (["documents.view_all"], "discard", 403),
    (["documents.view_all", "documents.edit"], "patch", 200),
    (["documents.view_all", "documents.edit"], "resolve", 403),
    (["documents.view_all", "documents.edit"], "discard", 403),
    (["documents.view_all", "documents.review"], "patch", 403),
    (["documents.view_all", "documents.review"], "resolve", 200),
    (["documents.view_all", "documents.review"], "discard", 200),
])
def test_review_actions_follow_permissions(env, permissions, action, status):
    draft = first_draft(env)
    seed_flags(env, draft, [dict(DUPLICATE_FLAG)])
    create_staff(env, permissions)
    staff = staff_login(env)
    client, _, headers, _, _ = staff

    if action == "patch":
        response = patch_row(staff, draft, 1, product_name="Staff")
    elif action == "resolve":
        response = client.post(f"{row_url(draft)}/flags/resolve", headers=headers, json={
            "version": 1, "codes": ["duplicate_row"],
        })
    else:
        response = client.post(f"{BASE}/{draft['id']}/discard", headers=headers, json={
            "version": 1, "reason": "Scarto di prova",
        })

    assert response.status_code == status, response.text


def test_review_mutations_require_csrf_and_are_bar_scoped(env):
    client, factory, headers, bar_id, _ = env
    draft = first_draft(env)
    csrf = headers["X-CSRF-Token"]
    no_csrf = {"Origin": ALLOWED_ORIGIN}

    calls = [
        ("patch", row_url(draft), {"version": 1, "product_name": "X"}),
        ("post", f"{BASE}/{draft['id']}/rows", {"version": 1, "product_name": "X", "quantity": "1", "sale_date": "2026-07-02"}),
        ("post", f"{row_url(draft)}/exclude", {"version": 1}),
        ("post", f"{row_url(draft)}/restore", {"version": 1}),
        ("post", f"{row_url(draft)}/flags/resolve", {"version": 1, "codes": ["x"]}),
        ("post", f"{BASE}/{draft['id']}/discard", {"version": 1, "reason": "x"}),
    ]

    for method, url, body in calls:
        response = getattr(client, method)(url, headers=no_csrf, json=body)
        assert response.status_code == 403, (url, response.text)

    with factory() as db:
        owner = db.scalar(select(User).where(User.email == "bank-import@example.test"))
        second_bar = Bar(name="Second PLU review bar")
        db.add(second_bar)
        db.flush()
        db.add(UserBarMembership(
            user_id=owner.id,
            bar_id=second_bar.id,
            role=MembershipRole.owner,
        ))
        second_bar_id = second_bar.id
        db.commit()

    assert select_bar(client, second_bar_id, csrf).status_code == 200

    response = patch_row(env, draft, 1, product_name="Altro bar")
    assert response.status_code == 404, response.text

    assert select_bar(client, bar_id, csrf).status_code == 200

    unchanged = client.get(f"{BASE}/{draft['id']}").json()
    assert unchanged["version"] == 1
    assert unchanged["rows"][0]["product_name"] == "Caffè"


def test_manual_review_accepts_signed_revenue(env):
    draft = first_draft(env)

    for value in ("-2.50", "0.00"):
        response = patch_row(
            env, draft, draft["version"], total=value
        )
        assert response.status_code == 200, response.text

        draft = response.json()
        row = draft["rows"][0]

        assert Decimal(row["total"]) == Decimal(value)
        assert Decimal(
            row["original_values"]["extracted_fields"]["total"]
        ) == Decimal("12.50")

    invalid = patch_row(
        env, draft, draft["version"], total="-2.501"
    )
    assert invalid.status_code == 422, invalid.text
