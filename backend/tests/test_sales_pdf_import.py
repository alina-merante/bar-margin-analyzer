import sys
from decimal import Decimal
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from bank_pdf_support import generate_pdfs, image_page, text  # noqa: E402
from app.services import sales_pdf_import  # noqa: E402


def page(*lines):
    """Pagina con righe di testo: ogni riga è (y, [(x, valore), ...])."""
    items = [text(x, y, value) for y, cells in lines for x, value in cells]
    return {"width": 595, "height": 842, "items": items}


ITALIAN_HEADER = (150, [(40, "Codice PLU"), (110, "Prodotto"), (300, "Quantità"), (370, "Prezzo"), (460, "Totale")])


@pytest.fixture(scope="module")
def plu_pdfs(tmp_path_factory):
    italian = page(
        (50, [(40, "Vendite per prodotto"), (300, "Dal 01/03/2024 al 31/03/2024")]),
        ITALIAN_HEADER,
        (170, [(40, "101"), (110, "Margherita"), (300, "2,5"), (370, "10,00"), (460, "25,00")]),
        (186, [(40, "102"), (110, "Acqua naturale"), (300, "3"), (370, "1,50"), (460, "4,50")]),
        (202, [(40, "102"), (110, "Acqua naturale"), (300, "3"), (370, "1,50"), (460, "4,50")]),
        (218, [(110, "Totale"), (300, "8,5"), (460, "34,50")]),
    )
    english_pages = [
        page(
            (150, [(40, "Product"), (250, "Qty"), (400, "Total"), (480, "Waiter")]),
            (170, [(40, "Pizza"), (250, "4"), (400, "48.00"), (480, "Mario")]),
            (186, [(40, "Pizza"), (250, "4"), (400, "48.00"), (480, "Mario")]),
            (202, [(40, "Page 1 of 2")]),
        ),
        page(
            (150, [(40, "Product"), (250, "Qty"), (400, "Total"), (480, "Waiter")]),
            (170, [(40, "Coffee"), (250, "1.5"), (400, "3.00"), (480, "Luca")]),
            (186, [(40, "Total"), (250, "9.5"), (400, "51.00")]),
        ),
    ]
    ocr = {"scan.pdf": [image_page(), image_page()]}
    return generate_pdfs(
        {"italian.pdf": [italian], "english.pdf": english_pages, **ocr},
        tmp_path_factory.mktemp("plu_pdfs"),
    )


def test_italian_layout_keeps_fractional_quantity_unit_price_and_page(plu_pdfs):
    result = sales_pdf_import.parse_sales_pdf(plu_pdfs["italian.pdf"], date_order="dmy")

    assert result.status == sales_pdf_import.STATUS_PARSED
    first = result.rows[0]
    assert first.plu == "101"
    assert first.product == "Margherita"
    assert first.quantity == Decimal("2.5")
    assert first.total == Decimal("25.00")
    assert first.source_page == 1
    assert "10,00" in first.raw
    assert first.period_start.isoformat() == "2024-03-01"
    assert first.period_end.isoformat() == "2024-03-31"
    assert first.issues == ()


def test_identical_rows_are_kept_and_summary_lines_are_skipped(plu_pdfs):
    result = sales_pdf_import.parse_sales_pdf(plu_pdfs["italian.pdf"], date_order="dmy")

    water = [row for row in result.rows if row.product == "Acqua naturale"]
    assert len(water) == 2
    assert water[0].raw == water[1].raw
    assert [row.product for row in result.rows] == ["Margherita", "Acqua naturale", "Acqua naturale"]
    assert {line.reason for line in result.skipped} >= {sales_pdf_import.SUMMARY_REASON}


def test_multipage_report_with_repeated_headers_and_waiter_column(plu_pdfs):
    result = sales_pdf_import.parse_sales_pdf(plu_pdfs["english.pdf"], date_order="mdy")

    assert [(row.product, row.source_page) for row in result.rows] == [
        ("Pizza", 1),
        ("Pizza", 1),
        ("Coffee", 2),
    ]
    assert result.rows[2].quantity == Decimal("1.5")
    assert result.rows[2].total == Decimal("3.00")
    reasons = [line.reason for line in result.skipped]
    assert sales_pdf_import.REPEATED_HEADER_REASON in reasons
    assert sales_pdf_import.FOOTER_REASON in reasons
    assert sales_pdf_import.SUMMARY_REASON in reasons
    assert "Mario" not in str(result.rows) and "Luca" not in str(result.rows)
    assert all("Waiter" not in header for header in result.header)
    assert sales_pdf_import.NO_TOTAL_NOTE not in result.notes


def test_ambiguous_and_uninterpretable_rows_are_flagged_not_invented(tmp_path_factory):
    specification = {
        "ambigui.pdf": [
            page(
                (150, [(40, "Prodotto"), (300, "Quantità")]),
                (170, [(40, "Tiramisù"), (300, "1,500")]),
                (186, [(40, "Totale")]),
                (202, [(40, "Nota cassa: sconto cliente")]),
            )
        ]
    }
    content = generate_pdfs(specification, tmp_path_factory.mktemp("ambigui"))["ambigui.pdf"]

    result = sales_pdf_import.parse_sales_pdf(content)

    first, note = result.rows
    assert first.quantity is None
    assert any("formato ambiguo" in issue for issue in first.issues)
    assert note.quantity is None and note.total is None
    assert sales_pdf_import.NO_NUMBERS_ISSUE in note.issues
    assert sales_pdf_import.NO_TOTAL_NOTE in result.notes


def test_scanned_pdf_returns_ocr_required(plu_pdfs):
    result = sales_pdf_import.parse_sales_pdf(plu_pdfs["scan.pdf"])

    assert result.requires_ocr
    assert result.ocr_pages == (1, 2)
    assert result.rows == ()


TWO_ROW_HEADER = (
    (140, [(40, "Codice PLU"), (110, "Prodotto"), (300, "Quantità"), (370, "Prezzo"), (460, "Prezzo")]),
    (156, [(370, "unitario"), (460, "totale")]),
)


def render(tmp_path_factory, name, *pages):
    return generate_pdfs({name: list(pages)}, tmp_path_factory.mktemp(name.replace(".", "_")))[name]


def test_two_row_header_separates_unit_price_from_total(tmp_path_factory):
    content = render(
        tmp_path_factory,
        "due_righe.pdf",
        page(
            *TWO_ROW_HEADER,
            (176, [(40, "101"), (110, "Margherita"), (300, "2,5"), (370, "10,00"), (460, "25,00")]),
        ),
    )

    result = sales_pdf_import.parse_sales_pdf(content, date_order="dmy")

    row = result.rows[0]
    assert row.product == "Margherita"
    assert row.quantity == Decimal("2.5")
    assert row.total == Decimal("25.00")
    assert "10,00" in row.raw
    assert "Prezzo unitario" in result.header and "Prezzo totale" in result.header
    assert row.issues == ()


def test_english_unit_price_and_sales_value_are_not_mixed(tmp_path_factory):
    content = render(
        tmp_path_factory,
        "english.pdf",
        page(
            (150, [(40, "Product"), (200, "Qty"), (260, "Unit price"), (380, "Sales value")]),
            (170, [(40, "Pizza"), (200, "4"), (260, "12.00"), (380, "48.00")]),
        ),
    )

    row = sales_pdf_import.parse_sales_pdf(content).rows[0]

    assert row.quantity == Decimal("4")
    assert row.total == Decimal("48.00")
    assert "12.00" in row.raw


def test_bare_price_header_without_total_is_flagged_not_used_as_revenue(tmp_path_factory):
    content = render(
        tmp_path_factory,
        "prezzo.pdf",
        page(
            (150, [(40, "Prodotto"), (300, "Quantità"), (370, "Prezzo")]),
            (170, [(40, "Tiramisù"), (300, "2"), (370, "6,00")]),
        ),
    )

    result = sales_pdf_import.parse_sales_pdf(content)

    row = result.rows[0]
    assert row.total is None
    assert "6,00" in row.raw
    assert any(issue.startswith(sales_pdf_import.AMBIGUOUS_VALUE_ISSUE) for issue in row.issues)
    assert sales_pdf_import.AMBIGUOUS_HEADER_NOTE in result.notes
    assert sales_pdf_import.NO_TOTAL_NOTE in result.notes


def test_product_name_wrapped_on_next_line_is_joined_and_flagged(tmp_path_factory):
    content = render(
        tmp_path_factory,
        "nomi.pdf",
        page(
            (150, [(40, "Prodotto"), (300, "Quantità"), (370, "Totale")]),
            (170, [(40, "Panino"), (300, "2"), (370, "12,00")]),
            (186, [(40, "al prosciutto cotto")]),
            (202, [(40, "Totale"), (370, "12,00")]),
        ),
    )

    result = sales_pdf_import.parse_sales_pdf(content)

    assert len(result.rows) == 1
    row = result.rows[0]
    assert row.product == "Panino al prosciutto cotto"
    assert row.raw[0] == "Panino al prosciutto cotto"
    assert row.total == Decimal("12.00")
    assert sales_pdf_import.NAME_CONTINUATION_ISSUE in row.issues


def test_two_row_header_repeated_across_pages_keeps_rows_per_page(tmp_path_factory):
    content = render(
        tmp_path_factory,
        "pagine.pdf",
        page(
            *TWO_ROW_HEADER,
            (176, [(40, "101"), (110, "Margherita"), (300, "2,5"), (370, "10,00"), (460, "25,00")]),
        ),
        page(
            *TWO_ROW_HEADER,
            (176, [(110, "Caffè"), (300, "1,5"), (370, "3,00"), (460, "4,50")]),
        ),
    )

    result = sales_pdf_import.parse_sales_pdf(content, date_order="dmy")

    assert [(row.product, row.source_page, row.total) for row in result.rows] == [
        ("Margherita", 1, Decimal("25.00")),
        ("Caffè", 2, Decimal("4.50")),
    ]
    assert sales_pdf_import.REPEATED_HEADER_REASON in [line.reason for line in result.skipped]


def test_mixed_pdf_keeps_readable_rows_and_reports_incomplete(tmp_path_factory):
    content = render(
        tmp_path_factory,
        "misto.pdf",
        page(
            (150, [(40, "Prodotto"), (300, "Quantità"), (370, "Totale")]),
            (170, [(40, "Margherita"), (300, "2"), (370, "20,00")]),
        ),
        image_page(),
    )

    result = sales_pdf_import.parse_sales_pdf(content)

    assert result.status == sales_pdf_import.STATUS_PARTIAL
    assert result.requires_ocr
    assert result.ocr_pages == (2,)
    assert [row.product for row in result.rows] == ["Margherita"]
    assert sales_pdf_import.INCOMPLETE_NOTE in result.notes


@pytest.mark.parametrize(
    ("period_line", "expected_note"),
    [
        ("Periodo: marzo 2024", ""),
        ("Dal 01/03 al 31/03", "periodo non interpretabile"),
    ],
)
def test_period_without_daily_dates_keeps_original_text_without_invented_dates(
    tmp_path_factory, period_line, expected_note
):
    content = render(
        tmp_path_factory,
        "periodo.pdf",
        page(
            (50, [(40, period_line)]),
            (150, [(40, "Prodotto"), (300, "Quantità"), (370, "Totale")]),
            (170, [(40, "Margherita"), (300, "2"), (370, "20,00")]),
        ),
    )

    result = sales_pdf_import.parse_sales_pdf(content)

    assert result.period_text == period_line
    row = result.rows[0]
    assert row.sale_date is None
    assert row.period_start is None and row.period_end is None
    if expected_note:
        assert any(expected_note in note for note in result.notes)


@pytest.mark.parametrize("quantity, valid", [
    ("1,2345", True),
    ("1,23456", False),
])
def test_pdf_quantity_four_decimal_boundary(tmp_path, quantity, valid):
    content = generate_pdfs({
        "precision.pdf": [
            page(
                ITALIAN_HEADER,
                (170, [
                    (40, "101"), (110, "Caffè"),
                    (300, quantity), (370, "1,00"),
                    (460, "2,00"),
                ]),
            )
        ]
    }, tmp_path)["precision.pdf"]

    row = sales_pdf_import.parse_sales_pdf(content).rows[0]

    if valid:
        assert row.quantity == Decimal("1.2345")
        assert row.issues == ()
    else:
        assert row.quantity is None
        assert "quantità: più di 4 decimali" in row.issues
