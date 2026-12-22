"""Test del parser dei movimenti bancari su estratti conto SINTETICI.

Una parte dei test usa PDF nativi reali (pdf-lib + Poppler), il resto usa parole
con coordinate costruite a mano: il parser non dipende dalla sorgente del testo.
"""

import json
import logging
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from bank_pdf_documents import (  # noqa: E402
    COLS_A,
    COLS_B,
    HEADER_A,
    HEADER_B,
    bank_pdfs,  # noqa: F401 - pytest fixture
)
from bank_pdf_support import build_page, pages_to_content, text  # noqa: E402
from app.services import bank_pdf_text  # noqa: E402
from app.services import bank_statement_parser as parser  # noqa: E402
from app.services.bank_statement_common import (  # noqa: E402
    BankStatementError,
    PageContent,
    StatementLimits,
)

D = Decimal


def parse_pdf(content: bytes):
    if shutil.which("pdftotext") is None:
        pytest.skip("Poppler non disponibile")
    extraction = bank_pdf_text.extract_pdf_pages(content)
    return parser.parse_statement(extraction.pages)


def parse_pages(pages: list[dict], **kwargs):
    return parser.parse_statement(pages_to_content(pages), **kwargs)


def codes(transaction) -> list[str]:
    return [flag.code for flag in transaction.flags]


def warning_codes(result) -> list[str]:
    return [warning.code for warning in result.warnings]


def page_a(rows, **kwargs):
    return build_page(COLS_A, HEADER_A, rows, **kwargs)


def page_b(rows, **kwargs):
    return build_page(COLS_B, HEADER_B, rows, **kwargs)


# --------------------------------------------------------------------------- #
# PDF nativi reali, layout diversi
# --------------------------------------------------------------------------- #


def test_dare_avere_statement_over_two_pages(bank_pdfs):
    result = parse_pdf(bank_pdfs["a_dare_avere.pdf"])

    assert result.layout_recognized
    assert result.completeness == parser.COMPLETE
    assert not result.needs_review
    assert not result.requires_ocr and result.ocr_pages == ()
    assert result.invalid_rows == []
    assert result.page_count == 2

    got = [
        (t.page, t.booking_date.isoformat(), t.value_date.isoformat(), t.description, t.amount, t.running_balance)
        for t in result.transactions
    ]
    assert got == [
        (1, "2026-01-02", "2026-01-02", "Pagamento POS Fornitore Rossi Rif. operazione 12345", D("-120.50"), D("879.50")),
        (1, "2026-01-05", "2026-01-07", "Bonifico da Cliente Bianchi", D("2500.00"), D("3379.50")),
        (1, "2026-01-10", "2026-01-10", "Addebito utenza luce", D("-1234.56"), D("2144.94")),
        (2, "2026-01-15", "2026-01-15", "Incasso POS", D("300.00"), D("2444.94")),
        (2, "2026-01-20", "2026-01-20", "Commissioni bancarie", D("-10.00"), D("2434.94")),
    ]

    # La descrizione su due righe è unita e la cosa è segnalata solo come informazione.
    assert codes(result.transactions[0]) == ["descrizione_su_piu_righe"]
    assert result.transactions[0].flags[0].severity == parser.INFO
    # Le coordinate della riga unita coprono entrambe le righe.
    x0, y0, x1, y1 = result.transactions[0].bbox
    assert x0 < 45 and y1 - y0 > 15


def test_balances_and_summaries_are_excluded_and_reconciled(bank_pdfs):
    result = parse_pdf(bank_pdfs["a_dare_avere.pdf"])

    assert result.balances.opening == D("1000.00")
    assert result.balances.closing == D("2434.94")
    assert (result.balances.period_start.isoformat(), result.balances.period_end.isoformat()) == (
        "2026-01-01",
        "2026-01-31",
    )
    assert (result.balances.total_debits, result.balances.total_credits) == (D("1365.06"), D("2800.00"))
    check = result.balance_check
    assert (check.status, check.expected, check.actual, check.difference) == (
        parser.BALANCE_OK, D("1434.94"), D("1434.94"), D("0.00"),
    )
    assert check.totals_status == parser.BALANCE_OK
    assert check.running_balance_status == parser.BALANCE_OK
    descriptions = " ".join(t.description for t in result.transactions)
    for excluded in ("Saldo", "Totale", "Pagina", "ESEMPIO", "Descrizione"):
        assert excluded not in descriptions


def test_international_format_iso_dates_and_signed_amounts(bank_pdfs):
    result = parse_pdf(bank_pdfs["b_importo_iso.pdf"])

    assert result.completeness == parser.COMPLETE
    assert [(t.booking_date.isoformat(), t.amount) for t in result.transactions] == [
        ("2026-02-01", D("-45.30")),
        ("2026-02-02", D("1500.00")),
        ("2026-02-03", D("-1200.00")),
    ]
    assert all(t.value_date is None and not t.flags for t in result.transactions)
    assert result.balance_check.status == parser.BALANCE_OK


def test_two_digit_years_and_identical_movements_are_kept_and_flagged(bank_pdfs):
    result = parse_pdf(bank_pdfs["c_uscite_entrate.pdf"])

    assert [t.amount for t in result.transactions] == [D("-89.90"), D("-89.90"), D("412.00"), D("-1100.00")]
    assert result.transactions[0].booking_date.isoformat() == "2026-03-03"
    first, second, third, _ = result.transactions
    assert "movimento_identico" in codes(first) and "movimento_identico" in codes(second)
    assert "movimento_identico" not in codes(third)
    assert first.needs_review and "row" in first.fields_to_verify
    assert "movimenti_identici" in warning_codes(result)
    # Nessun saldo: la quadratura non è verificabile ma l'estrazione resta completa.
    assert result.balance_check.status == parser.BALANCE_NOT_AVAILABLE
    assert "quadratura_non_verificabile" in warning_codes(result)
    assert result.completeness == parser.COMPLETE and result.needs_review


def test_two_line_header_and_dates_without_year(bank_pdfs):
    result = parse_pdf(bank_pdfs["d_intestazione_doppia.pdf"])

    assert result.completeness == parser.COMPLETE
    assert [(t.booking_date.isoformat(), t.value_date.isoformat(), t.amount) for t in result.transactions] == [
        ("2026-03-03", "2026-03-03", D("-76.40")),
        ("2026-03-30", "2026-03-31", D("980.00")),
    ]
    assert all("anno_dedotto" in codes(t) for t in result.transactions)
    assert not any(flag.severity == parser.REVIEW for t in result.transactions for flag in t.flags)


def test_free_text_document_is_not_recognized(bank_pdfs):
    result = parse_pdf(bank_pdfs["testo_libero.pdf"])

    assert not result.layout_recognized
    assert result.transactions == [] and result.invalid_rows == []
    assert result.completeness == parser.UNRECOGNIZED
    assert "layout_non_riconosciuto" in warning_codes(result)
    assert result.needs_review


def test_scanned_pdf_requires_ocr(bank_pdfs):
    result = parse_pdf(bank_pdfs["scansione.pdf"])

    assert result.completeness == parser.REQUIRES_OCR
    assert result.requires_ocr and result.ocr_pages == (1, 2)
    assert result.transactions == []
    assert "layout_non_riconosciuto" not in warning_codes(result)


def test_mixed_pdf_is_partial_and_names_the_pages_to_read_with_ocr(bank_pdfs):
    result = parse_pdf(bank_pdfs["misto.pdf"])

    assert result.completeness == parser.PARTIAL
    assert result.ocr_pages == (2,)
    assert len(result.transactions) == 3 and {t.page for t in result.transactions} == {1}
    assert "pagine_da_leggere_con_ocr" in warning_codes(result)
    assert result.needs_review
    # Un solo saldo disponibile: la quadratura non può essere dichiarata corretta.
    assert result.balance_check.status == parser.BALANCE_NOT_AVAILABLE


def test_result_is_json_serializable_and_amounts_are_decimal(bank_pdfs):
    result = parse_pdf(bank_pdfs["a_dare_avere.pdf"])

    assert all(isinstance(t.amount, Decimal) for t in result.transactions)
    payload = json.loads(json.dumps(result.to_dict()))
    assert payload["transactions"][0]["amount"] == "-120.50"
    assert payload["transactions"][0]["bbox"] and payload["transactions"][0]["page"] == 1
    assert payload["completeness"] == "complete"
    assert payload["balance_check"]["status"] == "ok"
    assert payload["ocr_pages"] == []


# --------------------------------------------------------------------------- #
# Importi
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "raw, value, ambiguous, integer_only",
    [
        ("1.234,56", D("1234.56"), False, False),
        ("1,234.56", D("1234.56"), False, False),
        ("1234,56", D("1234.56"), False, False),
        ("1234.56", D("1234.56"), False, False),
        ("12,5", D("12.50"), False, False),
        ("1.234.567,89", D("1234567.89"), False, False),
        ("-12,50", D("-12.50"), False, False),
        ("12,50-", D("-12.50"), False, False),
        ("(12,50)", D("-12.50"), False, False),
        ("+12,50", D("12.50"), False, False),
        ("−12,50", D("-12.50"), False, False),
        ("€12,50", D("12.50"), False, False),
        ("1'234.56", D("1234.56"), False, False),
        ("1.234", D("1234.00"), True, False),
        ("1,234", D("1234.00"), True, False),
        ("100", D("100.00"), False, True),
        ("1.234.567", D("1234567.00"), False, True),
    ],
)
def test_amount_formats(raw, value, ambiguous, integer_only):
    token = parser.parse_amount_text(raw)

    assert token.error is None
    assert token.signed == value and isinstance(token.signed, Decimal)
    assert (token.ambiguous, token.integer_only) == (ambiguous, integer_only)


@pytest.mark.parametrize("raw", ["12,345,67", "1234.567", "1.2.3.4", "-12,50-", "99999999999,00", "12,"])
def test_malformed_amounts_are_errors_not_guesses(raw):
    token = parser.parse_amount_text(raw)

    assert token is not None and token.value is None and token.error


@pytest.mark.parametrize("raw", ["Bonifico", "12/05/2026", "", "-", "A1"])
def test_non_numeric_text_is_not_an_amount(raw):
    assert parser.parse_amount_text(raw) is None


def test_ambiguous_and_integer_amounts_are_flagged_for_review():
    result = parse_pages(
        [
            page_b(
                [
                    {"date": "2026-02-01", "desc": "Mille e duecento", "amount": "1.234"},
                    {"date": "2026-02-02", "desc": "Senza decimali", "amount": "100"},
                    {"date": "2026-02-03", "desc": "Normale", "amount": "-45,30"},
                ]
            )
        ]
    )

    first, second, third = result.transactions
    assert "importo_ambiguo" in codes(first) and first.amount == D("1234.00")
    assert "importo_senza_decimali" in codes(second)
    assert codes(third) == []
    assert first.fields_to_verify == ["amount"]
    assert result.needs_review


def test_malformed_amount_makes_the_row_invalid_and_extraction_partial():
    result = parse_pages(
        [
            page_b(
                [
                    {"date": "2026-02-01", "desc": "Buono", "amount": "-45,30"},
                    {"date": "2026-02-02", "desc": "Importo sbagliato", "amount": "12,345,67"},
                ]
            )
        ]
    )

    assert len(result.transactions) == 1
    assert [row.code for row in result.invalid_rows] == ["importo_non_valido"]
    assert "Importo sbagliato" in result.invalid_rows[0].text
    assert result.completeness == parser.PARTIAL


def test_split_sign_token_is_joined_to_the_amount():
    page = page_b([{"date": "2026-02-01", "desc": "Prelievo", "amount": "12,00"}])
    amount_item = next(item for item in page["items"] if item["text"] == "12,00")
    amount_item["text"] = "12,00"
    page["items"].append(text(amount_item["x"] - 60, amount_item["y"], "-", align="right"))
    # Il segno è a 60 punti dall'importo: troppo lontano per essere unito.
    far = parse_pages([page])
    assert far.transactions[0].amount == D("12.00")

    page["items"][-1]["x"] = amount_item["x"] - 25.5
    close = parse_pages([page])
    assert close.transactions[0].amount == D("-12.00")


# --------------------------------------------------------------------------- #
# Segno: Dare/Avere, importo con segno e controlli di coerenza
# --------------------------------------------------------------------------- #


def test_unsigned_single_column_without_balances_keeps_the_sign_unverified():
    result = parse_pages(
        [
            page_b(
                [
                    {"date": "2026-02-01", "desc": "Incasso A", "amount": "10,00"},
                    {"date": "2026-02-02", "desc": "Pagamento B", "amount": "20,00"},
                ]
            )
        ]
    )

    assert all("segno_non_verificabile" in codes(t) for t in result.transactions)
    assert "segno_non_verificabile" in warning_codes(result)


def test_unsigned_single_column_is_confirmed_by_matching_balances():
    result = parse_pages(
        [
            page_b(
                [
                    {"desc": "Opening balance", "balance": "100,00"},
                    {"date": "2026-02-01", "desc": "Incasso A", "amount": "10,00"},
                    {"date": "2026-02-02", "desc": "Incasso B", "amount": "20,00"},
                    {"desc": "Closing balance", "balance": "130,00"},
                ]
            )
        ]
    )

    assert result.balance_check.status == parser.BALANCE_OK
    assert not any("segno_non_verificabile" in codes(t) for t in result.transactions)


def test_balance_mismatch_makes_the_extraction_partial():
    result = parse_pages(
        [
            page_a(
                [
                    {"desc": "Saldo iniziale", "balance": "1.000,00"},
                    {"date": "02/01/2026", "value": "02/01/2026", "desc": "Spesa", "debit": "100,00"},
                    {"desc": "Saldo finale", "balance": "800,00"},
                ]
            )
        ]
    )

    check = result.balance_check
    assert check.status == parser.BALANCE_MISMATCH
    assert (check.expected, check.actual, check.difference) == (D("-200.00"), D("-100.00"), D("100.00"))
    assert result.completeness == parser.PARTIAL
    assert "quadratura_non_corretta" in warning_codes(result)
    assert not check.debit_credit_inversion_suspected


def test_swapped_debit_and_credit_is_reported_as_a_suspected_inversion():
    result = parse_pages(
        [
            page_a(
                [
                    {"desc": "Saldo iniziale", "balance": "1.000,00"},
                    # Il documento è coerente se "Avere" sono le uscite: l'ipotesi Dare=uscite non torna.
                    {"date": "02/01/2026", "value": "02/01/2026", "desc": "Spesa", "credit": "100,00"},
                    {"desc": "Saldo finale", "balance": "900,00"},
                ]
            )
        ]
    )

    assert result.balance_check.status == parser.BALANCE_MISMATCH
    assert result.balance_check.debit_credit_inversion_suspected
    assert "possibile_inversione_dare_avere" in warning_codes(result)
    # Il segno non viene corretto in silenzio.
    assert result.transactions[0].amount == D("100.00")


def test_totals_in_the_document_are_checked_against_the_movements():
    result = parse_pages(
        [
            page_a(
                [
                    {"date": "02/01/2026", "value": "02/01/2026", "desc": "Spesa", "debit": "100,00"},
                    {"desc": "Totale dare", "debit": "150,00"},
                ]
            )
        ]
    )

    assert result.balance_check.totals_status == parser.BALANCE_MISMATCH
    assert "totali_non_coincidenti" in warning_codes(result)
    assert result.completeness == parser.PARTIAL


def test_running_balance_mismatch_flags_only_the_inconsistent_row():
    result = parse_pages(
        [
            page_a(
                [
                    {"date": "02/01/2026", "value": "02/01/2026", "desc": "Uno", "debit": "10,00", "balance": "990,00"},
                    {"date": "03/01/2026", "value": "03/01/2026", "desc": "Due", "debit": "10,00", "balance": "980,00"},
                    {"date": "04/01/2026", "value": "04/01/2026", "desc": "Tre", "debit": "10,00", "balance": "900,00"},
                ]
            )
        ]
    )

    assert result.balance_check.running_balance_status == parser.BALANCE_MISMATCH
    assert result.completeness == parser.PARTIAL
    assert result.needs_review
    uno, due, tre = result.transactions
    assert "saldo_progressivo_non_coerente" in codes(tre)
    assert not any("saldo_progressivo_non_coerente" in codes(t) for t in (uno, due))


def test_running_balance_in_reverse_chronological_order_is_consistent():
    result = parse_pages(
        [
            page_a(
                [
                    {"date": "04/01/2026", "value": "04/01/2026", "desc": "Tre", "credit": "50,00", "balance": "1.040,00"},
                    {"date": "03/01/2026", "value": "03/01/2026", "desc": "Due", "debit": "10,00", "balance": "990,00"},
                    {"date": "02/01/2026", "value": "02/01/2026", "desc": "Uno", "debit": "10,00", "balance": "1.000,00"},
                ]
            )
        ]
    )

    assert result.balance_check.running_balance_status == parser.BALANCE_OK
    assert not any("saldo_progressivo_non_coerente" in codes(t) for t in result.transactions)


def test_amount_between_debit_and_credit_columns_is_flagged_as_uncertain():
    page = page_a([{"date": "02/01/2026", "value": "02/01/2026", "desc": "Spesa", "debit": "100,00"}])
    amount = next(item for item in page["items"] if item["text"] == "100,00")
    amount["x"] = 452  # a metà tra "Dare" (420) e "Avere" (485)

    result = parse_pages([page])

    assert "colonna_incerta" in codes(result.transactions[0])


def test_row_with_amounts_in_both_debit_and_credit_is_invalid():
    result = parse_pages(
        [
            page_a(
                [
                    {"date": "02/01/2026", "value": "02/01/2026", "desc": "Doppio", "debit": "10,00", "credit": "10,00"},
                    {"date": "03/01/2026", "value": "03/01/2026", "desc": "Regolare", "debit": "5,00"},
                ]
            )
        ]
    )

    assert [row.code for row in result.invalid_rows] == ["dare_e_avere"]
    assert [t.description for t in result.transactions] == ["Regolare"]
    assert result.completeness == parser.PARTIAL


def test_negative_amount_in_debit_column_is_flagged_not_silently_fixed():
    result = parse_pages(
        [page_a([{"date": "02/01/2026", "value": "02/01/2026", "desc": "Storno?", "debit": "-10,00"}])]
    )

    assert result.transactions[0].amount == D("-10.00")
    assert "segno_incoerente" in codes(result.transactions[0])


# --------------------------------------------------------------------------- #
# Date
# --------------------------------------------------------------------------- #


def test_invalid_calendar_date_makes_the_row_invalid():
    result = parse_pages(
        [
            page_a(
                [
                    {"date": "31/02/2026", "value": "31/02/2026", "desc": "Data impossibile", "debit": "10,00"},
                    {"date": "03/01/2026", "value": "03/01/2026", "desc": "Valida", "debit": "5,00"},
                ]
            )
        ]
    )

    assert [(row.code, row.page) for row in result.invalid_rows] == [("data_non_valida", 1)]
    assert len(result.transactions) == 1 and result.completeness == parser.PARTIAL


def test_invalid_value_date_is_flagged_and_not_used():
    result = parse_pages(
        [page_a([{"date": "03/01/2026", "value": "99/99/2026", "desc": "Valuta strana", "debit": "5,00"}])]
    )

    transaction = result.transactions[0]
    assert transaction.value_date is None
    assert "data_valuta_non_valida" in codes(transaction)
    assert "value_date" in transaction.fields_to_verify


def test_mixed_day_month_evidence_flags_every_ambiguous_date():
    result = parse_pages(
        [
            page_a(
                [
                    {"date": "03/04/2026", "value": "03/04/2026", "desc": "Ambigua", "debit": "1,00"},
                    {"date": "04/25/2026", "value": "04/25/2026", "desc": "Mese prima", "debit": "2,00"},
                    {"date": "13/05/2026", "value": "13/05/2026", "desc": "Giorno prima", "debit": "3,00"},
                    {"date": "05/05/2026", "value": "05/05/2026", "desc": "Uguale", "debit": "4,00"},
                ]
            )
        ]
    )

    ambiguous, month_first, day_first, same = result.transactions
    assert "data_ambigua" in codes(ambiguous)
    assert month_first.booking_date.isoformat() == "2026-04-25"
    assert day_first.booking_date.isoformat() == "2026-05-13"
    assert "data_ambigua" not in codes(same)
    assert "formato_data_ambiguo" in warning_codes(result)


def test_italian_day_first_is_the_default_without_contrary_evidence():
    result = parse_pages(
        [page_a([{"date": "03/04/2026", "value": "03/04/2026", "desc": "Italiana", "debit": "1,00"}])]
    )

    assert result.transactions[0].booking_date.isoformat() == "2026-04-03"
    assert codes(result.transactions[0]) == []


def test_date_outside_the_declared_period_is_flagged():
    result = parse_pages(
        [
            page_a(
                [{"date": "05/02/2026", "value": "05/02/2026", "desc": "Fuori periodo", "debit": "1,00"}],
                top_lines=("Estratto conto dal 01/01/2026 al 31/01/2026",),
            )
        ]
    )

    assert "data_fuori_periodo" in codes(result.transactions[0])


def test_date_without_year_and_without_period_is_invalid():
    result = parse_pages(
        [page_a([{"date": "03/04", "value": "03/04", "desc": "Senza anno", "debit": "1,00"}])]
    )

    assert [row.code for row in result.invalid_rows] == ["anno_mancante"]
    assert result.transactions == []


# --------------------------------------------------------------------------- #
# Righe e pagine
# --------------------------------------------------------------------------- #


def test_description_over_three_lines_is_joined_in_order():
    result = parse_pages(
        [
            page_a(
                [
                    {
                        "date": "02/01/2026", "value": "02/01/2026",
                        "desc": "Bonifico SEPA|a favore di Mario Verdi|causale: fattura 18", "debit": "10,00",
                    },
                    {"date": "03/01/2026", "value": "03/01/2026", "desc": "Altro", "debit": "1,00"},
                ]
            )
        ]
    )

    assert result.transactions[0].description == "Bonifico SEPA a favore di Mario Verdi causale: fattura 18"
    assert result.transactions[1].description == "Altro"


def test_text_far_below_the_table_is_not_merged_into_the_last_movement():
    page = page_a([{"date": "02/01/2026", "value": "02/01/2026", "desc": "Ultimo", "debit": "10,00"}])
    page["items"].append(text(184, 600, "Nota legale della banca non pertinente"))

    result = parse_pages([page])

    assert result.transactions[0].description == "Ultimo"


def test_row_without_amount_and_row_without_date_are_reported_not_invented():
    page = page_a(
        [
            {"date": "02/01/2026", "value": "02/01/2026", "desc": "Senza importo"},
            {"desc": "Importo orfano", "debit": "10,00"},
            {"date": "04/01/2026", "value": "04/01/2026", "desc": "Regolare", "debit": "5,00"},
        ]
    )

    result = parse_pages([page])

    assert sorted(row.code for row in result.invalid_rows) == ["data_mancante", "importo_mancante"]
    assert [t.description for t in result.transactions] == ["Regolare"]
    assert result.completeness == parser.PARTIAL


def test_missing_description_is_flagged():
    result = parse_pages(
        [page_a([{"date": "02/01/2026", "value": "02/01/2026", "debit": "10,00"}])]
    )

    assert result.transactions[0].description == ""
    assert "descrizione_mancante" in codes(result.transactions[0])


def test_page_without_repeated_header_uses_the_previous_layout():
    first = page_a([{"date": "02/01/2026", "value": "02/01/2026", "desc": "Uno", "debit": "10,00"}])
    second = build_page(
        COLS_A, [], [{"date": "03/01/2026", "value": "03/01/2026", "desc": "Due", "credit": "20,00"}]
    )

    result = parse_pages([first, second])

    assert [t.amount for t in result.transactions] == [D("-10.00"), D("20.00")]
    notice = [w for w in result.warnings if w.code == "intestazione_non_ripetuta"]
    assert [(w.page, w.severity) for w in notice] == [(2, parser.INFO)]
    assert result.completeness == parser.COMPLETE


def test_lines_above_a_repeated_header_are_not_added_to_the_previous_movement():
    first = page_a([{"date": "02/01/2026", "value": "02/01/2026", "desc": "Uno", "debit": "10,00"}])
    second = page_a(
        [{"date": "03/01/2026", "value": "03/01/2026", "desc": "Due", "debit": "5,00"}],
        top_lines=("Intestazione della banca", "IT00 X000 0000 0000 0000 0000"),
    )

    result = parse_pages([first, second])

    assert [t.description for t in result.transactions] == ["Uno", "Due"]


def test_rows_without_any_recognizable_table_are_reported():
    page = {
        "width": 595, "height": 842,
        "items": [text(40, 100, "03/01/2026"), text(120, 100, "Pagamento"), text(300, 100, "12,50")],
    }

    result = parse_pages([page])

    assert result.completeness == parser.UNRECOGNIZED
    assert "pagina_non_interpretata" in warning_codes(result)
    assert result.transactions == []


def test_conflicting_header_columns_are_reported_as_ambiguous():
    cols = {**COLS_B, "amount2": COLS_B["amount"].__class__(300, "right")}
    header = [{"date": "Date", "desc": "Description", "amount": "Importo", "amount2": "Importo"}]

    result = parse_pages([build_page(cols, header, [{"date": "2026-02-01", "desc": "X", "amount": "1,00"}])])

    assert "intestazione_ambigua" in warning_codes(result)
    assert result.transactions == []
    assert result.completeness != parser.COMPLETE


def test_pages_flagged_for_ocr_are_skipped_even_if_they_contain_words():
    content = pages_to_content([page_b([{"date": "2026-02-01", "desc": "X", "amount": "-1,00"}])])
    flagged = PageContent(1, content[0].width, content[0].height, content[0].words, needs_ocr=True)

    result = parser.parse_statement([flagged])

    assert result.transactions == [] and result.ocr_pages == (1,)
    assert result.completeness == parser.REQUIRES_OCR


# --------------------------------------------------------------------------- #
# Limiti, log, isolamento dalla sorgente
# --------------------------------------------------------------------------- #


def test_transaction_limit_is_enforced():
    rows = [
        {"date": f"2026-02-0{day}", "desc": f"Movimento {day}", "amount": "-1,00"} for day in range(1, 5)
    ]

    with pytest.raises(BankStatementError) as error:
        parse_pages([page_b(rows)], limits=StatementLimits(max_transactions=3))

    assert error.value.code == "troppi_movimenti"
    assert "massimo tre" in str(error.value)
    assert len(parse_pages([page_b(rows)], limits=StatementLimits(max_transactions=4)).transactions) == 4


def test_identical_movements_are_never_removed():
    row = {"date": "2026-02-01", "desc": "Caffè", "amount": "-1,20"}
    result = parse_pages([page_b([row, dict(row), dict(row)])])

    assert len(result.transactions) == 3
    assert all("movimento_identico" in codes(t) for t in result.transactions)


def test_parsing_never_logs_document_text(caplog):
    caplog.set_level(logging.DEBUG)

    parse_pages([page_b([{"date": "2026-02-01", "desc": "Fornitore Riservato", "amount": "9.876,54"}])])

    assert "Riservato" not in caplog.text and "9.876" not in caplog.text


def test_parser_has_no_dependency_on_the_pdf_service():
    source = (BACKEND_DIR / "app" / "services" / "bank_statement_parser.py").read_text(encoding="utf-8")

    assert "bank_pdf_text" not in source and "subprocess" not in source


def test_isolated_amount_on_the_next_line_completes_the_previous_movement():
    page = page_a([{"date": "02/01/2026", "value": "02/01/2026", "desc": "Importo a capo"}])
    amount_y = max(item["y"] for item in page["items"]) + 11
    page["items"].append(text(420, amount_y, "42,00", align="right"))

    result = parse_pages([page])

    assert [(t.description, t.amount) for t in result.transactions] == [("Importo a capo", D("-42.00"))]
    assert result.invalid_rows == []
