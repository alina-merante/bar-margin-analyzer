import pytest

from test_bank_statement_parser import (
    page_a, parse_pages, warning_codes, parser, D,
)


MOVEMENT = {
    "date": "02/01/2026",
    "value": "02/01/2026",
    "desc": "Pagamento fornitore",
    "debit": "100,00",
}


@pytest.mark.parametrize("value", ["1.234", "12,34,56"])
def test_invalid_opening_balance(value):
    result = parse_pages([page_a([
        {"desc": "Saldo iniziale", "balance": value},
        MOVEMENT,
        {"desc": "Saldo finale", "balance": "900,00"},
    ])])

    assert result.balances.opening is None
    assert result.balance_check.status != parser.BALANCE_OK
    assert result.completeness == parser.PARTIAL
    assert "saldo_non_leggibile" in warning_codes(result)


@pytest.mark.parametrize(
    "label, field",
    [
        ("Saldo iniziale", "opening"),
        ("Saldo finale", "closing"),
    ],
)
def test_conflicting_balances(label, field):
    result = parse_pages([page_a([
        MOVEMENT,
        {"desc": label, "balance": "1.000,00"},
        {"desc": label, "balance": "1.200,00"},
    ])])

    assert getattr(result.balances, field) is None
    assert result.completeness == parser.PARTIAL
    assert result.needs_review


@pytest.mark.parametrize(
    "label, column, field",
    [
        ("Totale dare", "debit", "total_debits"),
        ("Totale avere", "credit", "total_credits"),
    ],
)
def test_conflicting_totals(label, column, field):
    result = parse_pages([page_a([
        MOVEMENT,
        {"desc": label, column: "100,00"},
        {"desc": label, column: "150,00"},
    ])])

    assert getattr(result.balances, field) is None
    assert result.completeness == parser.PARTIAL
    assert "totali_contrastanti" in warning_codes(result)


def test_identical_totals_are_accepted():
    result = parse_pages([page_a([
        MOVEMENT,
        {"desc": "Totale dare", "debit": "100,00"},
        {"desc": "Totale dare", "debit": "100,00"},
    ])])

    assert result.balances.total_debits == D("100.00")
    assert result.balance_check.totals_status == parser.BALANCE_OK
    assert "totali_contrastanti" not in warning_codes(result)


def test_ambiguous_total_requires_review():
    result = parse_pages([page_a([
        MOVEMENT,
        {"desc": "Totale dare", "debit": "1.234"},
    ])])

    assert result.balances.total_debits is None
    assert result.completeness == parser.PARTIAL
    assert "totale_non_leggibile" in warning_codes(result)
