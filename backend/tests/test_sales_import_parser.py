import datetime as dt
import sys
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import Workbook

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.services import bank_excel, sales_import

HEADER = ["Prodotto", "Quantità", "Totale"]


def parse(text, mapping=None, filename="vendite.csv", **kwargs):
    return sales_import.parse_sales_file(filename, text.encode("utf-8"), mapping, **kwargs)


def xlsx_bytes(rows, header=HEADER, extra_sheets=0):
    workbook = Workbook()
    sheet = workbook.active
    if header is not None:
        sheet.append(header)
    for row in rows:
        sheet.append(row)
    for _ in range(extra_sheets):
        workbook.create_sheet().append(["extra", "sheet"])
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# --- Formati CSV ----------------------------------------------------------------


def test_csv_italian_headers_semicolon_and_italian_numbers():
    result = parse(
        "Prodotto;Quantità;Totale;Codice PLU;Categoria;Data\n"
        "Caffè;2;3,50;1001;Bar;03/07/2026\n",
        date_order="dmy",
    )

    row = result.rows[0]
    assert result.file_format == "csv"
    assert (row.product, row.plu, row.category) == ("Caffè", "1001", "Bar")
    assert row.quantity == Decimal("2")
    assert row.total == Decimal("3.50")
    assert row.sale_date == dt.date(2026, 7, 3)
    assert row.issues == ()


def test_csv_english_headers_comma_delimiter_and_international_numbers():
    result = parse('product,qty,total\nTea,1.5,"1,234.50"\n')

    row = result.rows[0]
    assert row.quantity == Decimal("1.5")
    assert row.total == Decimal("1234.50")
    assert row.issues == ()


def test_tab_delimiter_is_detected():
    result = parse("product\tqty\ttotal\nTea\t1\t2,5\n")

    assert result.rows[0].total == Decimal("2.5")


def test_cp1252_csv_is_decoded_when_not_utf8():
    content = "Prodotto;Quantità;Totale\nCaffè;1;2\n".encode("cp1252")

    result = sales_import.parse_sales_file("vendite.csv", content)

    assert result.rows[0].product == "Caffè"


def test_csv_utf8_bom_is_removed_from_header():
    content = "\ufeffProdotto;Quantità;Totale\nCaffè;1;2\n".encode("utf-8")

    assert sales_import.parse_sales_file("vendite.csv", content).columns == {
        "product": 0, "quantity": 1, "total": 2,
    }


# --- Quantità e importi -----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0.35", Decimal("0.35")),
        ("2,5", Decimal("2.5")),
        ("1,2345", Decimal("1.2345")),
        ("1.2345", Decimal("1.2345")),
        ("1234.567", Decimal("1234.567")),
        ("1.234,5", Decimal("1234.5")),
    ],
)
def test_fractional_quantities_keep_exact_decimal_value(text, expected):
    row = parse(f"prodotto;quantità;totale\nA;{text};1\n").rows[0]

    assert row.quantity == expected
    assert row.issues == ()


@pytest.mark.parametrize("text", ["1,500", "1.000", "12.500", "0,500"])
def test_ambiguous_numbers_are_flagged_not_guessed(text):
    row = parse(f"prodotto;quantità;totale\nA;{text};2\n").rows[0]

    assert row.quantity is None
    assert any("ambiguo" in issue for issue in row.issues)


@pytest.mark.parametrize("text", ["12,5,3", "1.2.3", "1,234,5", "abc", "--1", "1,23456", "1.23456"])
def test_invalid_quantities_are_flagged(text):
    row = parse(f"prodotto;quantità;totale\nA;{text};2\n").rows[0]

    assert row.quantity is None
    assert row.needs_review


def test_total_with_more_than_two_decimals_is_flagged():
    row = parse("prodotto;quantità;totale\nA;1;10.1234\n").rows[0]

    assert row.total is None
    assert any("più di 2 decimali" in issue for issue in row.issues)


def test_negative_total_is_kept_as_is():
    row = parse("prodotto;quantità;totale\nA;-1;-3,5\n").rows[0]

    assert (row.quantity, row.total) == (Decimal("-1"), Decimal("-3.5"))


# --- Righe -----------------------------------------------------------------------


def test_missing_required_values_are_flagged_per_row():
    result = parse("prodotto;quantità;totale\n;1;2\nA;;2\nA;1;\n")

    assert all(row.needs_review for row in result.rows[:2])
    assert "prodotto: campo obbligatorio mancante" in result.rows[0].issues
    assert "quantità: campo obbligatorio mancante" in result.rows[1].issues
    assert result.rows[2].issues == ()


def test_identical_rows_are_kept_with_their_source_rows():
    result = parse("prodotto;quantità;totale\nCaffè;1;2\nCaffè;1;2\n")

    assert [row.source_row for row in result.rows] == [2, 3]
    assert result.rows[0].product == result.rows[1].product == "Caffè"
    assert result.rows[0].quantity == result.rows[1].quantity == Decimal("1")


def test_blank_rows_are_skipped_but_keep_physical_line_numbers():
    result = parse("prodotto;quantità;totale\nA;1;1\n\n;;\nB;2;2\n")

    assert [(row.product, row.source_row) for row in result.rows] == [("A", 2), ("B", 5)]


def test_row_limit_is_enforced(monkeypatch):
    monkeypatch.setattr(bank_excel, "MAX_DATA_ROWS", 1)

    with pytest.raises(sales_import.SalesImportError, match="supera 1 righe"):
        parse("prodotto;quantità;totale\nA;1;1\nB;1;1\n")


# --- Date e periodo ----------------------------------------------------------------


def test_period_columns_and_sale_date_are_parsed():
    result = parse(
        "Prodotto;Quantità;Totale;Dal;Al;Data\n"
        "A;1;2;2026-07-01;2026-07-31;2026-07-15\n"
    )

    row = result.rows[0]
    assert (row.period_start, row.period_end, row.sale_date) == (
        dt.date(2026, 7, 1), dt.date(2026, 7, 31), dt.date(2026, 7, 15),
    )
    assert row.issues == ()


def test_date_outside_period_is_flagged():
    row = parse(
        "Prodotto;Quantità;Totale;Dal;Al;Data\nA;1;2;2026-07-01;2026-07-31;2026-08-01\n"
    ).rows[0]

    assert "data fuori dal periodo indicato" in row.issues


def test_inverted_period_is_flagged():
    row = parse("Prodotto;Quantità;Totale;Dal;Al\nA;1;2;2026-07-31;2026-07-01\n").rows[0]

    assert "periodo non valido: inizio successivo alla fine" in row.issues


def test_incomplete_period_is_flagged():
    row = parse("Prodotto;Quantità;Totale;Dal;Al\nA;1;2;2026-07-01;\n").rows[0]

    assert "periodo incompleto: indicare inizio e fine" in row.issues


@pytest.mark.parametrize("value", ["03/07/26", "2026/07/03", "31/02/2026", "03.07.2026x"])
def test_unrecognized_or_ambiguous_dates_are_flagged(value):
    row = parse(f"Prodotto;Quantità;Totale;Data\nA;1;2;{value}\n").rows[0]

    assert row.sale_date is None
    assert any(issue.startswith("data:") for issue in row.issues)


# --- Intestazioni ------------------------------------------------------------------


def test_missing_required_headers_are_rejected():
    with pytest.raises(sales_import.SalesImportError, match="obbligatorie non riconosciute: quantità"):
        parse("Prodotto;Totale\nA;2\n")


def test_ambiguous_header_columns_are_rejected():
    with pytest.raises(sales_import.SalesImportError, match="ambigue per: quantità"):
        parse("Prodotto;Quantità;Qta;Totale\nA;1;1;2\n")


def test_file_without_content_is_rejected():
    with pytest.raises(sales_import.SalesImportError, match="non contiene dati"):
        parse("\n\n  \n")


def test_manual_mapping_by_header_name_and_index():
    result = parse(
        "Art;Pezzi;Importo;Note\nCaffè;2;3,5;x\n",
        mapping={"product": "Art", "quantity": "pezzi", "total": 2},
    )

    assert result.columns == {"product": 0, "quantity": 1, "total": 2}
    assert result.rows[0].total == Decimal("3.5")


def test_manual_mapping_overrides_ambiguous_auto_detection():
    result = parse(
        "Prodotto;Quantità;Qta;Totale\nA;1;9;2\n",
        mapping={"product": 0, "quantity": 2, "total": 3},
    )

    assert result.rows[0].quantity == Decimal("9")


@pytest.mark.parametrize(
    ("mapping", "message"),
    [
        ({"product": 0, "quantity": 1, "total": 2, "color": 3}, "sconosciuti: color"),
        ({"product": 0, "quantity": 1, "total": 1}, "più campi"),
        ({"product": 0, "quantity": 1, "total": 9}, "Indice colonna non valido"),
        ({"product": 0, "quantity": 1, "total": "nope"}, "Intestazione non trovata"),
        ({"product": 0, "quantity": 1, "total": True}, "Riferimento colonna non valido"),
    ],
)
def test_invalid_manual_mappings_are_rejected(mapping, message):
    with pytest.raises(sales_import.SalesImportError, match=message):
        parse("Art;Pezzi;Importo\nA;1;2\n", mapping=mapping)


def test_manual_mapping_without_total_is_accepted():
    result = parse("Art;Pezzi\nA;2\n", mapping={"product": 0, "quantity": 1})

    assert result.rows[0].total is None
    assert result.rows[0].issues == ()


# --- File non validi ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("vendite.csv", b"", "vuoto"),
        ("vendite.pdf", b"%PDF", "Formato non supportato"),
        ("vendite.xlsx", b"not an excel file", "corrupted"),
        ("vendite.xls", b"not an excel file", "corrupted"),
        ("vendite.xlsx", b"", "empty"),
        ("vendite.xlsx", xlsx_bytes([["A", 1, 2]], extra_sheets=1), "single sheet"),
    ],
)
def test_invalid_files_are_rejected(filename, content, message):
    with pytest.raises(sales_import.SalesImportError, match=message):
        sales_import.parse_sales_file(filename, content)


def test_csv_size_limit_uses_the_shared_limit():
    content = b"prodotto;quantita;totale\n" + b"a" * bank_excel.MAX_EXCEL_BYTES

    with pytest.raises(sales_import.SalesImportError) as exc_info:
        sales_import.parse_sales_file("vendite.csv", content)

    assert exc_info.value.status_code == 413


# --- Excel --------------------------------------------------------------------------


def test_xlsx_native_values_keep_decimal_precision():
    content = xlsx_bytes(
        [
            ["Caffè", 0.5, 3.5, 1001],
            ["Acqua", 0.1 + 0.2, 1.1, None],
        ],
        header=["Prodotto", "Quantità", "Totale", "Codice PLU"],
    )

    result = sales_import.parse_sales_file("vendite.xlsx", content)

    assert result.file_format == "xlsx"
    assert result.header_row == 1
    assert result.rows[0].quantity == Decimal("0.5")
    assert result.rows[0].total == Decimal("3.5")
    assert result.rows[0].plu == "1001"
    assert result.rows[1].quantity == Decimal("0.3")
    assert result.rows[1].total == Decimal("1.1")
    assert result.rows[1].plu is None
    assert result.rows[1].source_row == 3


def test_xlsx_text_and_native_dates_are_both_accepted():
    content = xlsx_bytes(
        [
            ["A", 1, 2, None, dt.date(2026, 7, 3)],
            ["B", 1, 2, None, "2026-07-04"],
        ],
        header=["Prodotto", "Quantità", "Totale", "Codice", "Data"],
    )

    result = sales_import.parse_sales_file("vendite.xlsx", content)

    assert [row.sale_date for row in result.rows] == [dt.date(2026, 7, 3), dt.date(2026, 7, 4)]


def test_xlsx_formula_without_cached_value_is_flagged():
    content = xlsx_bytes([["A", "=1+2", 2]])

    row = sales_import.parse_sales_file("vendite.xlsx", content).rows[0]

    assert row.quantity is None
    assert row.needs_review


def test_xls_path_uses_the_shared_safe_reader(monkeypatch):
    grid = [
        [("text", "Prodotto"), ("text", "Quantità"), ("text", "Totale")],
        [("text", "Caffè"), ("number", 2.0), ("number", 3.5)],
    ]
    monkeypatch.setattr(bank_excel, "_read_xls", lambda content: [grid])

    result = sales_import.parse_sales_file("vendite.xls", b"placeholder")

    assert result.file_format == "xls"
    assert result.rows[0].quantity == Decimal("2")
    assert result.rows[0].total == Decimal("3.5")


# --- Valori malformati, CSV difettosi, intestazioni ------------------------------


@pytest.mark.parametrize("text", ["1 2", "1 000,50", "1\u00a02", "1€2", "- 1", "1,2 3"])
def test_numbers_with_inner_spaces_or_symbols_are_not_joined(text):
    row = parse(f"prodotto;quantità;totale\nA;{text};1\n").rows[0]

    assert row.quantity is None
    assert any(issue.startswith("quantità:") for issue in row.issues)


def test_currency_symbol_at_the_edge_is_accepted():
    row = parse("prodotto;quantità;totale\nA;1;3,50 €\n").rows[0]

    assert row.total == Decimal("3.50")
    assert row.issues == ()


def test_excel_value_with_too_many_decimals_is_flagged_not_rounded():
    content = xlsx_bytes([["Caffè", 1, 1.005]])

    row = sales_import.parse_sales_file("vendite.xlsx", content).rows[0]

    assert row.total is None
    assert "totale: più di 2 decimali" in row.issues


def test_unclosed_quote_is_rejected_instead_of_swallowing_rows():
    with pytest.raises(sales_import.SalesImportError, match="File CSV non valido"):
        parse('prodotto;quantità;totale\n"Caffè;1;2\nTè;1;2\n')


def test_text_after_closing_quote_is_rejected():
    with pytest.raises(sales_import.SalesImportError, match="File CSV non valido"):
        parse('prodotto;quantità;totale\n"Caffè"x;1;2\n')


def test_values_beyond_header_are_kept_and_flagged():
    row = parse("prodotto;quantità;totale\nA;1;2;extra\n").rows[0]

    assert row.raw == ("A", "1", "2", "extra")
    assert "valore non associato a un campo (colonna 4)" in row.issues


def test_unnamed_column_with_data_is_flagged():
    row = parse("prodotto;;quantità;totale\nA;x;1;2\n").rows[0]

    assert "valore non associato a un campo (colonna 2)" in row.issues


def test_incomplete_row_is_flagged_and_raw_values_kept():
    row = parse("prodotto;quantità;totale\nA\n").rows[0]

    assert row.raw == ("A",)
    assert "riga incompleta: 1 colonne su 3" in row.issues
    assert "quantità: campo obbligatorio mancante" in row.issues


def test_row_with_omitted_trailing_total_has_null_total_without_issue():
    row = parse("prodotto;quantità;totale\nA;1\n").rows[0]

    assert row.quantity == Decimal("1")
    assert row.total is None
    assert row.issues == ()


def test_file_without_total_column_is_accepted_with_null_totals():
    result = parse("prodotto;quantità\nA;1\nB;2,5\n")

    assert [row.total for row in result.rows] == [None, None]
    assert all(row.issues == () for row in result.rows)


def test_empty_csv_total_cell_stays_null_without_issue():
    row = parse("prodotto;quantità;totale\nA;1;\n").rows[0]

    assert row.total is None
    assert row.issues == ()


def test_empty_excel_total_cell_stays_null_without_issue():
    result = sales_import.parse_sales_file("vendite.xlsx", xlsx_bytes([["A", 1, None]]), None)

    assert result.rows[0].total is None
    assert result.rows[0].issues == ()


def test_present_invalid_total_is_still_flagged():
    row = parse("prodotto;quantità;totale\nA;1;abc\n").rows[0]

    assert row.total is None
    assert row.issues


def test_missing_product_is_still_flagged_when_total_column_absent():
    row = parse("prodotto;quantità\n;1\n").rows[0]

    assert "prodotto: campo obbligatorio mancante" in row.issues


@pytest.mark.parametrize("text", ["prodotto;quantità;totale\n", "prodotto;quantità;totale\n\n  \n"])
def test_header_only_file_is_rejected(text):
    with pytest.raises(sales_import.SalesImportError, match="solo intestazioni"):
        parse(text)


def test_header_row_can_be_selected_after_report_titles():
    text = "Report vendite luglio\nRegistratore: Modello X\n\nProdotto;Quantità;Totale\nCaffè;1;2\n"
    with pytest.raises(sales_import.SalesImportError, match="obbligatorie non riconosciute"):
        parse(text)

    result = parse(text, header_row=4)

    assert result.header_row == 4
    assert result.header == ("Prodotto", "Quantità", "Totale")
    assert [line.values[0] for line in result.preamble] == [
        "Report vendite luglio",
        "Registratore: Modello X",
    ]
    assert result.rows[0].source_row == 5
    assert result.rows[0].product == "Caffè"


@pytest.mark.parametrize("header_row", [0, 2, 99, "4"])
def test_invalid_header_row_selection_is_rejected(header_row):
    text = "Titolo\n\nProdotto;Quantità;Totale\nCaffè;1;2\n"

    with pytest.raises(sales_import.SalesImportError, match="intestazione"):
        parse(text, header_row=header_row)


def test_original_cell_values_are_kept_next_to_normalized_ones():
    row = parse("prodotto;quantità;totale\n  Caffè doppio ;1 2;2\n").rows[0]

    assert row.product == "Caffè doppio"
    assert row.raw == ("  Caffè doppio ", "1 2", "2")
    assert row.quantity is None
    assert "quantità: spazi interni non ammessi" in row.issues


# --- Date ambigue -----------------------------------------------------------------


def test_ambiguous_slash_date_requires_explicit_order():
    row = parse("Prodotto;Quantità;Totale;Data\nA;1;2;03/07/2026\n").rows[0]

    assert row.sale_date is None
    assert "data: formato ambiguo: indicare l'ordine GG/MM o MM/GG" in row.issues


@pytest.mark.parametrize(
    ("value", "order", "expected"),
    [
        ("03/07/2026", "dmy", dt.date(2026, 7, 3)),
        ("03/07/2026", "mdy", dt.date(2026, 3, 7)),
        ("13/07/2026", None, dt.date(2026, 7, 13)),
        ("07/13/2026", None, dt.date(2026, 7, 13)),
        ("03/03/2026", None, dt.date(2026, 3, 3)),
    ],
)
def test_slash_dates_are_read_only_when_order_is_unambiguous_or_declared(value, order, expected):
    row = parse(f"Prodotto;Quantità;Totale;Data\nA;1;2;{value}\n", date_order=order).rows[0]

    assert row.sale_date == expected
    assert row.issues == ()


def test_impossible_date_is_flagged():
    row = parse("Prodotto;Quantità;Totale;Data\nA;1;2;2026-02-30\n").rows[0]

    assert row.sale_date is None
    assert "data: data non valida" in row.issues


def test_unknown_date_order_is_rejected():
    with pytest.raises(sales_import.SalesImportError, match="Ordine date non valido"):
        parse("prodotto;quantità;totale\nA;1;2\n", date_order="ymd")


@pytest.mark.parametrize("quantity, valid", [
    (1.2345, True),
    (1.23456, False),
])
def test_excel_quantity_four_decimal_boundary(quantity, valid):
    content = xlsx_bytes([["Caffè", quantity, 1]])
    row = sales_import.parse_sales_file("vendite.xlsx", content).rows[0]

    if valid:
        assert row.quantity == Decimal("1.2345")
        assert row.issues == ()
    else:
        assert row.quantity is None
        assert "quantità: più di 4 decimali" in row.issues
