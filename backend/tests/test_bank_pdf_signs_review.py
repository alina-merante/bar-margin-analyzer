import pytest

from test_bank_statement_parser import (
    page_a, page_b, parse_pages, codes,
)


@pytest.mark.parametrize("amount", ["20,00", "150,00"])
def test_negative_amount_does_not_validate_unsigned_amount(amount):
    result = parse_pages([page_b([
        {"date": "2026-02-01", "desc": "Uscita", "amount": "-10,00"},
        {"date": "2026-02-02", "desc": "Movimento", "amount": amount},
    ])])

    first, second = result.transactions
    assert "segno_non_verificabile" not in codes(first)
    assert "segno_non_verificabile" in codes(second)


@pytest.mark.parametrize("amount", ["+20,00", "-20,00"])
def test_explicit_sign_does_not_require_sign_review(amount):
    result = parse_pages([page_b([
        {"date": "2026-02-01", "desc": "Movimento", "amount": amount},
    ])])

    assert len(result.transactions) == 1
    assert "segno_non_verificabile" not in codes(result.transactions[0])


def test_ambiguous_value_date_requires_review():
    result = parse_pages([page_a([
        {
            "date": "03/04/2026",
            "value": "04/05/2026",
            "desc": "Movimento ambiguo",
            "debit": "10,00",
        },
        {
            "date": "04/25/2026",
            "value": "04/25/2026",
            "desc": "Formato americano",
            "debit": "20,00",
        },
        {
            "date": "13/05/2026",
            "value": "13/05/2026",
            "desc": "Formato italiano",
            "debit": "30,00",
        },
    ])])

    transaction = result.transactions[0]

    assert "data_ambigua" in codes(transaction)
    assert "data_valuta_ambigua" in codes(transaction)
    assert "value_date" in transaction.fields_to_verify
