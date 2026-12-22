import datetime as dt
import re
import sys
import zipfile
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.models import Document, Transaction
from app.routers import documents as documents_module
from app.routers import imports as imports_module
from app.services import bank_excel

from test_document_granular_access import set_permissions
from test_operational_tenant_scope import (
    ALLOWED_ORIGIN,
    login,
    operational_environment,  # noqa: F401 - pytest fixture
    seed_bars,
    select_bar,
)

FIXTURES = Path(__file__).parent / "fixtures" / "bank_excel"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
HEADER = ["date", "description", "amount"]


def make_xlsx(rows, header=HEADER, setup=None):
    workbook = Workbook()
    sheet = workbook.active
    if header is not None:
        sheet.append(header)
    for row in rows:
        sheet.append(row)
    if setup:
        setup(workbook, sheet)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def valid_xlsx():
    return make_xlsx(
        [
            [dt.date(2026, 7, 3), "Card purchase - Grocery Excel Test", -12.35],
            [None, None, None],
            [dt.datetime(2026, 7, 4, 15, 30), "POS Excel Test", 1250.10],
        ]
    )


def post_bank(client, csrf_token, filename, content, data=None, content_type=None):
    return client.post(
        "/imports/bank-csv",
        headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": csrf_token},
        files={"file": (filename, content, content_type or XLSX_TYPE)},
        data=data or {},
    )


@pytest.fixture
def excel_env(operational_environment):  # noqa: F811
    client, _engine, factory, api = operational_environment
    api.include_router(documents_module.router)
    ids = seed_bars(factory)
    csrf_token = login(client, "owner@example.test")
    assert select_bar(client, ids["bar_one"], csrf_token).status_code == 200
    return client, factory, ids, csrf_token, api


# --- Parser -----------------------------------------------------------------


def test_xlsx_native_dates_signed_amounts_and_blank_rows():
    rows = bank_excel.parse_bank_excel("xlsx", valid_xlsx())

    assert rows == [
        (dt.date(2026, 7, 3), "Card purchase - Grocery Excel Test", Decimal("-12.35")),
        (dt.date(2026, 7, 4), "POS Excel Test", Decimal("1250.10")),
    ]


def test_xlsx_preserves_monetary_precision_and_text_values():
    content = make_xlsx(
        [
            ["2026-07-01", "Float noise", 0.1 + 0.2],
            [dt.date(2026, 7, 2), "Large", 1234567.89],
            [dt.date(2026, 7, 3), "Integer", -40],
            [dt.date(2026, 7, 4), "  Text amount  ", " -7.50 "],
        ]
    )

    assert [amount for _d, _desc, amount in bank_excel.parse_bank_excel("xlsx", content)] == [
        Decimal("0.30"),
        Decimal("1234567.89"),
        Decimal("-40.00"),
        Decimal("-7.50"),
    ]
    assert bank_excel.parse_bank_excel("xlsx", content)[3][1] == "Text amount"


def test_xlsx_headers_are_case_insensitive_and_extra_columns_are_ignored():
    content = make_xlsx(
        [[dt.date(2026, 7, 3), "Movement", -5, "ignored"]],
        header=["Date", " Description ", "AMOUNT", "Notes"],
    )

    assert bank_excel.parse_bank_excel("xlsx", content) == [
        (dt.date(2026, 7, 3), "Movement", Decimal("-5.00"))
    ]


def test_xlsx_header_only_file_has_no_movements():
    assert bank_excel.parse_bank_excel("xlsx", make_xlsx([])) == []


def test_xlsx_uses_1904_date_system():
    def use_1904(workbook, _sheet):
        workbook.epoch = CALENDAR_MAC_1904

    content = make_xlsx([[dt.date(2026, 7, 3), "Mac epoch", -1]], setup=use_1904)

    assert bank_excel.parse_bank_excel("xlsx", content)[0][0] == dt.date(2026, 7, 3)


def test_xls_fixture_is_read_with_native_dates_and_amounts():
    rows = bank_excel.parse_bank_excel("xls", (FIXTURES / "valid.xls").read_bytes())

    assert rows == [
        (dt.date(2026, 7, 3), "SEPA Transfer - Fornitore Xls Test", Decimal("-12.35")),
        (dt.date(2026, 7, 4), "Incasso POS Xls Test", Decimal("1250.10")),
    ]


@pytest.mark.parametrize(
    ("extension", "content", "message"),
    [
        ("xlsx", b"", "empty"),
        ("xls", b"", "empty"),
        ("xlsx", b"not an excel file", "corrupted"),
        ("xlsx", b"PK\x03\x04truncated", "corrupted"),
        ("xls", b"not an excel file", "corrupted"),
        ("xls", valid_xlsx(), "corrupted"),
        ("xlsx", (FIXTURES / "valid.xls").read_bytes(), "corrupted"),
        ("xls", (FIXTURES / "invalid_amount.xls").read_bytes(), "line 3: amount"),
        ("xls", (FIXTURES / "missing_headers.xls").read_bytes(), "required headers"),
        ("xlsx", make_xlsx([], header=["data", "causale", "importo"]), "required headers"),
        ("xlsx", make_xlsx([], header=["date", "date", "description", "amount"]), "duplicated"),
        ("xlsx", make_xlsx([[dt.date(2026, 7, 3), "x", "twelve"]]), "line 2: amount"),
        ("xlsx", make_xlsx([[dt.date(2026, 7, 3), "x", "NaN"]]), "line 2: amount"),
        ("xlsx", make_xlsx([[dt.date(2026, 7, 3), "x", "1,234.50"]]), "line 2: amount"),
        ("xlsx", make_xlsx([[dt.date(2026, 7, 3), "x", 12.345]]), "two decimal"),
        ("xlsx", make_xlsx([[dt.date(2026, 7, 3), "x", 1e12]]), "out of range"),
        ("xlsx", make_xlsx([[dt.date(2026, 7, 3), "x", True]]), "line 2: amount"),
        ("xlsx", make_xlsx([["31/12/2026", "x", 1]]), "line 2: date"),
        ("xlsx", make_xlsx([[46000, "x", 1]]), "line 2: date"),
        ("xlsx", make_xlsx([[None, "x", 1]]), "line 2: date is required"),
        ("xlsx", make_xlsx([[dt.date(2026, 7, 3), None, 1]]), "line 2: description is required"),
        ("xlsx", make_xlsx([[dt.date(2026, 7, 3), 123, 1]]), "line 2: description"),
        ("xlsx", make_xlsx([[dt.date(2026, 7, 3), "x", None]]), "line 2: amount is required"),
    ],
    ids=lambda value: value if isinstance(value, str) else "data",
)
def test_invalid_excel_files_are_rejected(extension, content, message):
    with pytest.raises(bank_excel.BankExcelError, match=message):
        bank_excel.parse_bank_excel(extension, content)


def test_formula_without_stored_value_is_rejected():
    content = make_xlsx([[dt.date(2026, 7, 3), "Formula", "=1+2"]])

    with pytest.raises(bank_excel.BankExcelError, match="formula without a stored value"):
        bank_excel.parse_bank_excel("xlsx", content)


def test_row_made_only_of_formulas_without_value_is_not_skipped_as_empty():
    content = make_xlsx([["=DATE(2026,7,3)", '="x"', "=1+2"]])

    with pytest.raises(bank_excel.BankExcelError, match="formula without a stored value"):
        bank_excel.parse_bank_excel("xlsx", content)


def test_formula_cached_value_is_used_without_evaluating_the_formula():
    content = make_xlsx([[dt.date(2026, 7, 3), "Formula", "=1+2"]])
    archive = zipfile.ZipFile(BytesIO(content))
    sheet_xml = archive.read("xl/worksheets/sheet1.xml").decode()
    patched_xml, replacements = re.subn(r"(<f>1\+2</f>)\s*<v\s*/>|(<f>1\+2</f>)<v></v>", r"<f>1+2</f><v>41.5</v>", sheet_xml)
    assert replacements == 1
    patched = BytesIO()
    with zipfile.ZipFile(patched, "w") as output:
        for item in archive.infolist():
            data = patched_xml.encode() if item.filename == "xl/worksheets/sheet1.xml" else archive.read(item)
            output.writestr(item, data)

    assert bank_excel.parse_bank_excel("xlsx", patched.getvalue())[0][2] == Decimal("41.50")


def test_excel_error_cells_are_rejected():
    content = make_xlsx([[dt.date(2026, 7, 3), "x", "#DIV/0!"]])

    with pytest.raises(bank_excel.BankExcelError, match="Excel error"):
        bank_excel.parse_bank_excel("xlsx", content)


def test_workbook_with_several_data_sheets_is_rejected():
    def add_sheet(workbook, _sheet):
        workbook.create_sheet("Second").append(["anything"])

    content = make_xlsx([[dt.date(2026, 7, 3), "x", 1]], setup=add_sheet)

    with pytest.raises(bank_excel.BankExcelError, match="single sheet"):
        bank_excel.parse_bank_excel("xlsx", content)


def test_limits_on_size_rows_and_archive_content(monkeypatch):
    content = make_xlsx([[dt.date(2026, 7, 3), f"Row {i}", i] for i in range(3)])

    monkeypatch.setattr(bank_excel, "MAX_DATA_ROWS", 2)
    with pytest.raises(bank_excel.BankExcelError, match="exceeds 2 rows"):
        bank_excel.parse_bank_excel("xlsx", content)
    monkeypatch.undo()

    monkeypatch.setattr(bank_excel, "MAX_EXCEL_BYTES", 100)
    with pytest.raises(bank_excel.BankExcelError, match="limit") as exc_info:
        bank_excel.parse_bank_excel("xlsx", content)
    assert exc_info.value.status_code == 413
    monkeypatch.undo()

    monkeypatch.setattr(bank_excel, "MAX_ZIP_UNCOMPRESSED_BYTES", 1000)
    with pytest.raises(bank_excel.BankExcelError, match="too large"):
        bank_excel.parse_bank_excel("xlsx", content)
    monkeypatch.undo()

    monkeypatch.setattr(bank_excel, "MAX_SCANNED_ROWS", 2)
    with pytest.raises(bank_excel.BankExcelError, match="more than 2 rows"):
        bank_excel.parse_bank_excel("xlsx", content)


def test_xml_entity_declarations_are_rejected():
    content = make_xlsx([[dt.date(2026, 7, 3), "x", 1]])
    archive = zipfile.ZipFile(BytesIO(content))
    hostile = BytesIO()
    with zipfile.ZipFile(hostile, "w") as output:
        for item in archive.infolist():
            data = archive.read(item)
            if item.filename == "xl/worksheets/sheet1.xml":
                declaration = b'<!DOCTYPE worksheet [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
                data = re.sub(rb"^(<\?xml[^>]*\?>)?", lambda m: (m.group(1) or b"") + declaration, data, count=1)
            output.writestr(item, data)

    with pytest.raises(bank_excel.BankExcelError, match="corrupted"):
        bank_excel.parse_bank_excel("xlsx", hostile.getvalue())


def test_single_month_helper_follows_the_csv_rule():
    same_month = make_xlsx(
        [[dt.date(2026, 7, 3), "a", 1], [dt.date(2026, 7, 31), "b", 2]]
    )
    mixed = make_xlsx(
        [[dt.date(2026, 7, 31), "a", 1], [dt.date(2026, 8, 1), "b", 2]]
    )

    assert documents_module.single_month_from_bank_excel("xlsx", same_month) == "2026-07"
    assert documents_module.single_month_from_bank_excel("xlsx", mixed) is None
    assert documents_module.single_month_from_bank_excel("xlsx", b"broken") is None
    assert documents_module.single_month_from_bank_excel(
        "xls", (FIXTURES / "valid.xls").read_bytes()
    ) == "2026-07"


# --- Import endpoint --------------------------------------------------------


def test_xlsx_import_archives_original_and_links_transactions(excel_env):
    client, factory, ids, csrf_token, _api = excel_env
    content = valid_xlsx()
    category = client.post(
        "/categories",
        headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": csrf_token},
        json={"name": "Food"},
    ).json()
    assert client.post(
        "/rules",
        headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": csrf_token},
        json={"keyword": "grocery", "category_id": category["id"]},
    ).status_code == 200

    response = post_bank(client, csrf_token, "estratto.xlsx", content, {"month": "2026-09"})

    assert response.status_code == 200, response.text
    assert response.json() == {"imported_rows": 2, "skipped_rows": 0}
    with factory() as db:
        document = db.scalar(select(Document))
        transactions = db.scalars(select(Transaction).order_by(Transaction.date)).all()
        assert document.bar_id == ids["bar_one"]
        assert document.section == "bank"
        assert document.document_type == "XLSX"
        assert document.original_filename == "estratto.xlsx"
        assert document.stored_filename.endswith(".xlsx")
        assert document.month == "2026-07"
        assert document.file_url == f"/uploads/documents/{document.stored_filename}"
        assert document.preview_url == document.file_url
        assert [t.document_id for t in transactions] == [document.id, document.id]
        assert [(t.date, t.amount, t.bar_id) for t in transactions] == [
            (dt.date(2026, 7, 3), Decimal("-12.35"), ids["bar_one"]),
            (dt.date(2026, 7, 4), Decimal("1250.10"), ids["bar_one"]),
        ]
        assert transactions[0].counterparty == "Grocery Excel Test"
        assert transactions[0].category_id == category["id"]
        assert transactions[1].category_id is None
        stored = documents_module.get_document_path(document.stored_filename)
        assert Path(stored).read_bytes() == content

    listed = client.get("/documents", params={"month": "2026-07"}).json()
    assert [(row["document_type"], row["effective_date"], row["effective_date_end"]) for row in listed] == [
        ("XLSX", "2026-07-03", "2026-07-04")
    ]


def test_xls_import_archives_original_and_links_transactions(excel_env):
    client, factory, _ids, csrf_token, _api = excel_env
    content = (FIXTURES / "valid.xls").read_bytes()

    response = post_bank(
        client, csrf_token, "estratto.XLS", content, {"month": "2026-07"}, "application/vnd.ms-excel"
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"imported_rows": 2, "skipped_rows": 0}
    with factory() as db:
        document = db.scalar(select(Document))
        assert document.document_type == "XLS"
        assert document.stored_filename.endswith(".xls")
        assert Path(documents_module.get_document_path(document.stored_filename)).read_bytes() == content
        assert {t.document_id for t in db.scalars(select(Transaction))} == {document.id}


def test_duplicates_are_skipped_between_csv_and_excel_in_both_directions(excel_env):
    client, factory, ids, csrf_token, _api = excel_env
    csv_content = (
        b"date,description,amount\n"
        b"2026-07-03,Card purchase - Grocery Excel Test,-12.35\n"
        b"2026-07-04,POS Excel Test,1250.10\n"
    )

    first = post_bank(client, csrf_token, "bank.csv", csv_content, {"month": "2026-07"}, "text/csv")
    second = post_bank(client, csrf_token, "bank.xlsx", valid_xlsx(), {"month": "2026-07"})
    third = post_bank(
        client, csrf_token, "bank.xls", (FIXTURES / "valid.xls").read_bytes(), {"month": "2026-07"}
    )

    assert first.json() == {"imported_rows": 2, "skipped_rows": 0}
    assert second.json() == {"imported_rows": 0, "skipped_rows": 2}
    assert third.json() == {"imported_rows": 2, "skipped_rows": 0}  # different descriptions

    other_direction = post_bank(
        client,
        csrf_token,
        "bank-again.csv",
        b"date,description,amount\n2026-07-03,SEPA Transfer - Fornitore Xls Test,-12.350\n",
        {"month": "2026-07"},
        "text/csv",
    )
    assert other_direction.json() == {"imported_rows": 0, "skipped_rows": 1}
    with factory() as db:
        assert len(db.scalars(select(Transaction)).all()) == 4


def test_excel_import_into_existing_bank_document_and_month_rules(excel_env):
    client, factory, _ids, csrf_token, _api = excel_env
    mixed = make_xlsx(
        [
            [dt.date(2026, 7, 31), "Mixed July", -10],
            [dt.date(2026, 8, 1), "Mixed August", -20],
        ]
    )

    created = post_bank(client, csrf_token, "mixed.xlsx", mixed, {"month": "2026-09"})
    assert created.status_code == 200
    with factory() as db:
        document = db.scalar(select(Document))
        assert document.month == "2026-09"
        document_id = document.id

    appended = post_bank(
        client,
        csrf_token,
        "more.xlsx",
        make_xlsx([[dt.date(2026, 9, 5), "Appended", -1]]),
        {"document_id": str(document_id)},
    )
    assert appended.json() == {"imported_rows": 1, "skipped_rows": 0}
    combined = post_bank(
        client, csrf_token, "x.xlsx", mixed, {"document_id": str(document_id), "month": "2026-09"}
    )
    assert combined.status_code == 400
    with factory() as db:
        assert len(db.scalars(select(Document)).all()) == 1
        assert {t.document_id for t in db.scalars(select(Transaction))} == {document_id}


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("broken.xlsx", b"not a workbook"),
        ("broken.xls", b"not a workbook"),
        ("bad-amount.xls", (FIXTURES / "invalid_amount.xls").read_bytes()),
        ("bad-headers.xls", (FIXTURES / "missing_headers.xls").read_bytes()),
        ("bad-row.xlsx", make_xlsx([[dt.date(2026, 7, 3), "ok", -1], [dt.date(2026, 7, 4), "bad", "abc"]])),
        ("formula.xlsx", make_xlsx([[dt.date(2026, 7, 3), "formula", "=1+2"]])),
    ],
    ids=lambda value: value if isinstance(value, str) else "data",
)
def test_invalid_excel_import_leaves_no_document_files_or_transactions(excel_env, filename, content):
    client, factory, _ids, csrf_token, _api = excel_env
    upload_dir = Path(documents_module.get_document_path("x")).parent
    before = {path.name for path in upload_dir.iterdir()}

    response = post_bank(client, csrf_token, filename, content, {"month": "2026-07"})

    assert response.status_code == 400
    with factory() as db:
        assert db.scalars(select(Document)).all() == []
        assert db.scalars(select(Transaction)).all() == []
    assert {path.name for path in upload_dir.iterdir()} == before


def test_excel_import_rolls_back_document_file_and_transactions_on_failure(excel_env, monkeypatch):
    client, factory, _ids, csrf_token, _api = excel_env
    upload_dir = Path(documents_module.get_document_path("x")).parent
    before = {path.name for path in upload_dir.iterdir()}
    original = imports_module.import_bank_transactions

    def fail_after_first_row(rows, db, document_id, bar_id):
        original(rows[:1], db, document_id, bar_id)
        raise RuntimeError("simulated bank import failure")

    monkeypatch.setattr(imports_module, "import_bank_transactions", fail_after_first_row)

    with pytest.raises(RuntimeError, match="simulated bank import failure"):
        post_bank(client, csrf_token, "failed.xlsx", valid_xlsx(), {"month": "2026-07"})

    with factory() as db:
        assert db.scalars(select(Document)).all() == []
        assert db.scalars(select(Transaction)).all() == []
    assert {path.name for path in upload_dir.iterdir()} == before


def test_unsupported_oversized_and_unprotected_requests(excel_env, monkeypatch):
    client, factory, _ids, csrf_token, _api = excel_env

    for filename in ("bank.pdf", "bank.txt", "bank.xlsm", "bank"):
        response = post_bank(client, csrf_token, filename, b"x", {"month": "2026-07"})
        assert response.status_code == 400
        assert response.json()["detail"] == "Please upload a CSV or Excel file"

    monkeypatch.setattr(bank_excel, "MAX_EXCEL_BYTES", 100)
    oversized = post_bank(client, csrf_token, "big.xlsx", valid_xlsx(), {"month": "2026-07"})
    assert oversized.status_code == 413
    monkeypatch.undo()

    missing_csrf = client.post(
        "/imports/bank-csv",
        headers={"Origin": ALLOWED_ORIGIN},
        files={"file": ("bank.xlsx", valid_xlsx(), XLSX_TYPE)},
        data={"month": "2026-07"},
    )
    assert missing_csrf.status_code == 403
    with factory() as db:
        assert db.scalars(select(Document)).all() == []
        assert db.scalars(select(Transaction)).all() == []


def test_csv_import_still_creates_csv_document_with_preview(excel_env):
    client, factory, _ids, csrf_token, _api = excel_env

    response = post_bank(
        client,
        csrf_token,
        "bank.csv",
        b"date,description,amount\n2026-07-18,Commissioni bancarie luglio,-5.00\n",
        {"month": "2026-09"},
        "text/csv",
    )

    assert response.json() == {"imported_rows": 1, "skipped_rows": 0}
    with factory() as db:
        document = db.scalar(select(Document))
        assert document.document_type == "CSV"
        assert document.stored_filename.endswith(".csv")
        assert document.month == "2026-07"
        assert document.preview_url == "/uploads/previews/test.png"


# --- Tenant isolation, permissions and preview -------------------------------


def test_excel_import_and_preview_are_tenant_isolated(excel_env):
    client, factory, ids, csrf_token, _api = excel_env
    created = post_bank(client, csrf_token, "estratto.xlsx", valid_xlsx(), {"month": "2026-07"})
    assert created.status_code == 200
    with factory() as db:
        own_document_id = db.scalar(select(Document.id))

    own_preview = client.get(f"/documents/{own_document_id}/table-preview")
    assert own_preview.status_code == 200
    assert own_preview.json() == {
        "fields": ["date", "description", "amount"],
        "rows": [
            {"date": "2026-07-03", "description": "Card purchase - Grocery Excel Test", "amount": "-12.35"},
            {"date": "2026-07-04", "description": "POS Excel Test", "amount": "1250.10"},
        ],
    }

    assert select_bar(client, ids["bar_two"], csrf_token).status_code == 200
    assert client.get(f"/documents/{own_document_id}/table-preview").status_code == 404
    cross_tenant = post_bank(
        client, csrf_token, "estratto.xlsx", valid_xlsx(), {"document_id": str(own_document_id)}
    )
    assert cross_tenant.status_code == 404
    second_bar = post_bank(client, csrf_token, "estratto.xlsx", valid_xlsx(), {"month": "2026-07"})
    assert second_bar.json() == {"imported_rows": 2, "skipped_rows": 0}
    with factory() as db:
        assert sorted(t.bar_id for t in db.scalars(select(Transaction))) == (
            [ids["bar_one"]] * 2 + [ids["bar_two"]] * 2
        )


def test_excel_import_and_preview_require_permissions(excel_env):
    client, factory, ids, owner_csrf, app = excel_env
    created = post_bank(client, owner_csrf, "estratto.xlsx", valid_xlsx(), {"month": "2026-07"})
    assert created.status_code == 200
    with factory() as db:
        document_id = db.scalar(select(Document.id))

    set_permissions(factory, ids["staff"], ids["bar_one"], [])
    with TestClient(app) as staff:
        staff_csrf = login(staff, "staff@example.test")
        assert select_bar(staff, ids["bar_one"], staff_csrf).status_code == 200
        assert staff.get(f"/documents/{document_id}/table-preview").status_code == 403
        denied = post_bank(staff, staff_csrf, "s.xlsx", valid_xlsx(), {"month": "2026-07"})
        assert denied.status_code == 403

    set_permissions(factory, ids["staff"], ids["bar_one"], ["documents.view_own"])
    with TestClient(app) as staff:
        staff_csrf = login(staff, "staff@example.test")
        assert select_bar(staff, ids["bar_one"], staff_csrf).status_code == 200
        assert staff.get(f"/documents/{document_id}/table-preview").status_code == 404

    set_permissions(factory, ids["staff"], ids["bar_one"], ["documents.view_all"])
    with TestClient(app) as staff:
        staff_csrf = login(staff, "staff@example.test")
        assert select_bar(staff, ids["bar_one"], staff_csrf).status_code == 200
        assert staff.get(f"/documents/{document_id}/table-preview").status_code == 200

    with TestClient(app) as anonymous:
        assert anonymous.get(f"/documents/{document_id}/table-preview").status_code in {401, 403}


def test_table_preview_is_only_available_for_excel_bank_documents(excel_env):
    client, factory, ids, csrf_token, _api = excel_env
    post_bank(client, csrf_token, "bank.csv", b"date,description,amount\n2026-07-18,Csv,-5.00\n", {"month": "2026-07"}, "text/csv")
    with factory() as db:
        csv_document_id = db.scalar(select(Document.id))
        other = Document(
            bar_id=ids["bar_one"],
            month="2026-07",
            original_filename="sheet.xlsx",
            stored_filename="other-section.xlsx",
            section="other",
            document_type="XLSX",
            category="Documento tabellare",
            result="x",
            file_url="/uploads/documents/other-section.xlsx",
            preview_url="/uploads/documents/other-section.xlsx",
        )
        missing_file = Document(
            bar_id=ids["bar_one"],
            month="2026-07",
            original_filename="gone.xlsx",
            stored_filename="gone.xlsx",
            section="bank",
            document_type="XLSX",
            category="Documento tabellare",
            result="x",
            file_url="/uploads/documents/gone.xlsx",
            preview_url="/uploads/documents/gone.xlsx",
        )
        db.add_all([other, missing_file])
        db.commit()
        other_id, missing_id = other.id, missing_file.id

    for document_id in (csv_document_id, other_id, missing_id, 99999):
        assert client.get(f"/documents/{document_id}/table-preview").status_code == 404


def test_original_period_is_preserved_with_duplicate_movements(excel_env):
    client, factory, _ids, csrf_token, _api = excel_env

    first = post_bank(
        client, csrf_token, "original.xlsx",
        valid_xlsx(), {"month": "2026-07"},
    )
    assert first.json() == {"imported_rows": 2, "skipped_rows": 0}

    duplicate = post_bank(
        client, csrf_token, "duplicate.xlsx",
        valid_xlsx(), {"month": "2026-07"},
    )
    assert duplicate.json() == {"imported_rows": 0, "skipped_rows": 2}

    partial = post_bank(
        client, csrf_token, "partial.csv",
        (
            b"date,description,amount\n"
            b"2026-07-03,Card purchase - Grocery Excel Test,-12.35\n"
            b"2026-07-20,New movement,-50.00\n"
        ),
        {"month": "2026-07"},
        "text/csv",
    )
    assert partial.json() == {"imported_rows": 1, "skipped_rows": 1}

    listed = client.get(
        "/documents", params={"month": "2026-07"}
    ).json()

    by_name = {row["original_filename"]: row for row in listed}

    for filename in ("original.xlsx", "duplicate.xlsx"):
        assert by_name[filename]["effective_date"] == "2026-07-03"
        assert by_name[filename]["effective_date_end"] == "2026-07-04"

    assert by_name["partial.csv"]["effective_date"] == "2026-07-03"
    assert by_name["partial.csv"]["effective_date_end"] == "2026-07-20"

    with factory() as db:
        assert len(db.scalars(select(Transaction)).all()) == 3
        assert len(db.scalars(select(Document)).all()) == 3


@pytest.mark.parametrize(
    ("filename", "content", "expected_month", "start", "end"),
    [
        (
            "direct.xlsx",
            valid_xlsx(),
            "2026-07",
            "2026-07-03",
            "2026-07-04",
        ),
        (
            "direct.xls",
            (FIXTURES / "valid.xls").read_bytes(),
            "2026-07",
            "2026-07-03",
            "2026-07-04",
        ),
        (
            "direct.csv",
            b'date,description,amount\n2026-07-15,A,-10\n2026-07-20,B,20\n',
            "2026-07",
            "2026-07-15",
            "2026-07-20",
        ),
        (
            "mixed.xlsx",
            make_xlsx([
                [dt.date(2026, 7, 31), "July", -10],
                [dt.date(2026, 8, 1), "August", 20],
            ]),
            "2026-09",
            "2026-07-31",
            "2026-08-01",
        ),
        (
            "broken.xlsx",
            b"not a workbook",
            "2026-09",
            None,
            None,
        ),
    ],
)
def test_direct_bank_upload_preserves_original_period(
    excel_env, filename, content, expected_month, start, end
):
    client, factory, _ids, csrf_token, _api = excel_env

    response = client.post(
        "/documents/upload",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "X-CSRF-Token": csrf_token,
        },
        files={"file": (filename, content)},
        data={"month": "2026-09", "section": "bank"},
    )

    assert response.status_code == 200, response.text

    result = response.json()
    assert result["month"] == expected_month
    assert result["effective_date"] == start
    assert result["effective_date_end"] == end

    with factory() as db:
        document = db.scalar(
            select(Document).where(Document.id == result["id"])
        )
        assert document.period_start == (
            dt.date.fromisoformat(start) if start else None
        )
        assert document.period_end == (
            dt.date.fromisoformat(end) if end else None
        )
        assert len(db.scalars(select(Transaction)).all()) == 0


def test_import_parses_excel_only_once(excel_env, monkeypatch):
    client, factory, _ids, csrf_token, _api = excel_env

    original_parser = bank_excel.parse_bank_excel
    calls = []

    def counted_parser(extension, content):
        calls.append(extension)
        return original_parser(extension, content)

    monkeypatch.setattr(bank_excel, "parse_bank_excel", counted_parser)

    response = post_bank(
        client,
        csrf_token,
        "once.xlsx",
        valid_xlsx(),
        {"month": "2026-07"},
    )

    assert response.status_code == 200, response.text
    assert calls == ["xlsx"]


# --- Excel import and invoice reconciliation -------------------------------


@pytest.mark.parametrize("extension", ["xlsx", "xls"])
def test_excel_invoice_reconciliation_flow(excel_env, extension):
    from app.models import (
        Invoice,
        InvoiceStatus,
        InvoicePaymentLink,
        Payment,
        PaymentMethod,
    )
    from app.routers import finance, analytics
    from analytics_test_support import monthly_pnl, overview
    from finance_test_support import finance_request

    client, factory, ids, csrf_token, api = excel_env

    for router in (finance.router, analytics.router):
        existing_paths = {route.path for route in api.routes}
        router_paths = {route.path for route in router.routes}
        if not router_paths.issubset(existing_paths):
            assert not router_paths.intersection(existing_paths)
            api.include_router(router)

    bar_id = ids["bar_one"]
    client.headers["X-Expected-Bar-ID"] = str(bar_id)

    if extension == "xlsx":
        supplier = "Torrefazione Italiana"
        total = Decimal("250.00")
        expected_amounts = [Decimal("100.00"), Decimal("150.00")]
        content = make_xlsx([
            [dt.date(2026, 7, 3), "SEPA Transfer - Torrefazione Italiana", -100],
            [dt.date(2026, 7, 4), "SEPA Transfer - Torrefazione Italiana", -150],
            [dt.date(2026, 7, 5), "Incasso POS", 500],
        ])
        content_type = XLSX_TYPE
        expected_rows = 3
    else:
        supplier = "Fornitore Xls Test"
        total = Decimal("12.35")
        expected_amounts = [Decimal("12.35")]
        content = (FIXTURES / "valid.xls").read_bytes()
        content_type = "application/vnd.ms-excel"
        expected_rows = 2

    response = post_bank(
        client,
        csrf_token,
        f"reconciliation.{extension}",
        content,
        {"month": "2026-07"},
        content_type,
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "imported_rows": expected_rows,
        "skipped_rows": 0,
    }

    with factory() as db:
        db.info.update(
            finance_client=client,
            csrf_token=csrf_token,
            bar_id=bar_id,
        )

        def request(method, path, payload=None):
            response = finance_request(
                db, method, path, payload=payload
            )
            assert response.status_code == 200, response.text
            return response.json()

        document = db.scalar(
            select(Document).where(
                Document.original_filename ==
                f"reconciliation.{extension}"
            )
        )
        assert document is not None
        document_id = document.id

        transactions = db.scalars(
            select(Transaction)
            .where(Transaction.document_id == document_id)
            .order_by(Transaction.date)
        ).all()

        assert len(transactions) == expected_rows

        outgoing = [t for t in transactions if t.amount < 0]
        outgoing_ids = [t.id for t in outgoing]

        assert [abs(t.amount) for t in outgoing] == expected_amounts

        invoice = Invoice(
            bar_id=bar_id,
            supplier=supplier,
            invoice_number=f"EXCEL-E2E-{extension.upper()}",
            issue_date=dt.date(2026, 7, 1),
            due_date=dt.date(2026, 7, 31),
            total=total,
            vat=Decimal("0.00"),
            status=InvoiceStatus.pending,
        )

        db.add(invoice)
        db.commit()
        invoice_id = invoice.id

        def candidates():
            return request(
                "GET",
                f"/invoices/{invoice_id}/transaction-candidates",
            )

        def assert_state(linked, remaining):
            rows = request("GET", "/invoices")
            row = next(r for r in rows if r["id"] == invoice_id)

            assert row["linked_amount"] == float(linked)
            assert row["remaining_amount"] == float(remaining)
            assert row["status"] == (
                "paid" if remaining == 0 else "pending"
            )

            expected_expenses = total if remaining == 0 else Decimal("0")

            pnl = monthly_pnl(
                db,
                dt.date(2026, 7, 1),
                dt.date(2026, 8, 1),
            )

            dashboard = overview(month="2026-07", db=db)

            assert pnl["expenses"] == expected_expenses
            assert dashboard["pnl_summary"]["expenses"] == float(
                expected_expenses
            )

        initial = candidates()

        assert {c["id"] for c in initial["candidates"]} == set(
            outgoing_ids
        )
        assert initial["remaining_amount"] == float(total)

        assert all(
            c["confidence"] == (
                "reliable" if extension == "xls" else "possible"
            )
            for c in initial["candidates"]
        )

        assert db.scalars(select(Payment)).all() == []
        assert_state(Decimal("0"), total)

        linked = Decimal("0")

        for index, transaction_id in enumerate(outgoing_ids):
            result = request(
                "POST",
                f"/invoices/{invoice_id}/reconcile-transaction",
                {"transaction_id": transaction_id},
            )

            linked += expected_amounts[index]
            remaining = total - linked

            assert result["linked_amount"] == float(linked)
            assert result["remaining_amount"] == float(remaining)

            payment = db.get(Payment, result["payment_id"])

            assert payment.transaction_id == transaction_id
            assert payment.amount == expected_amounts[index]
            assert payment.method == PaymentMethod.bank_transfer

            assert_state(linked, remaining)

            if remaining > 0:
                assert transaction_id not in {
                    c["id"] for c in candidates()["candidates"]
                }

        # A second invoice cannot reuse an already linked movement.
        second_invoice = Invoice(
            bar_id=bar_id,
            supplier=supplier,
            invoice_number=f"EXCEL-REUSE-{extension.upper()}",
            issue_date=dt.date(2026, 7, 1),
            due_date=dt.date(2026, 7, 31),
            total=total,
            vat=Decimal("0.00"),
            status=InvoiceStatus.pending,
        )

        db.add(second_invoice)
        db.commit()
        second_invoice_id = second_invoice.id

        rejected = finance_request(
            db,
            "POST",
            f"/invoices/{second_invoice_id}/reconcile-transaction",
            payload={"transaction_id": outgoing_ids[-1]},
        )

        assert rejected.status_code == 409
        assert_state(total, Decimal("0"))

        # Remove the last payment without deleting the original movement.
        last_transaction_id = outgoing_ids[-1]

        payment = db.scalar(
            select(Payment).where(
                Payment.transaction_id == last_transaction_id
            )
        )

        payment_id = payment.id

        link = db.scalar(
            select(InvoicePaymentLink).where(
                InvoicePaymentLink.payment_id == payment_id
            )
        )

        result = request(
            "DELETE",
            f"/invoices/{invoice_id}/payments/{link.id}",
        )

        assert result["payment_deleted"] is True
        assert db.get(Payment, payment_id) is None

        kept = db.get(Transaction, last_transaction_id)

        assert kept is not None
        assert kept.document_id == document_id
        assert db.get(Document, document_id) is not None

        last_amount = expected_amounts[-1]

        assert_state(total - last_amount, last_amount)

        assert last_transaction_id in {
            c["id"] for c in candidates()["candidates"]
        }

        # Reconcile the released movement again.
        request(
            "POST",
            f"/invoices/{invoice_id}/reconcile-transaction",
            {"transaction_id": last_transaction_id},
        )

        assert_state(total, Decimal("0"))

        assert len(db.scalars(select(Payment)).all()) == len(
            outgoing_ids
        )

        assert len(db.scalars(select(InvoicePaymentLink)).all()) == len(
            outgoing_ids
        )

        assert len(db.scalars(select(Transaction)).all()) == expected_rows

        archived = db.get(Document, document_id)

        assert Path(
            documents_module.get_document_path(archived.stored_filename)
        ).read_bytes() == content
