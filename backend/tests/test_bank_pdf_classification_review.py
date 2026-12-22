import pytest

from test_bank_statement_parser import (
    page_a, parse_pages, D,
)


@pytest.mark.parametrize("description", [
    "Totale pagamento fatture",
    "Saldo fattura fornitore",
    "Saldo iniziale contratto",
    "Saldo finale finanziamento",
    "Totale dare fornitore",
    "Totale avere cliente",
    "Riepilogo pagamento POS",
    "Riporto credito commerciale",
])
def test_dated_movements_are_not_excluded(description):
    result = parse_pages([page_a([
        {
            "date": "02/01/2026",
            "value": "02/01/2026",
            "desc": description,
            "debit": "100,00",
        },
    ])])

    assert len(result.transactions) == 1
    assert result.transactions[0].description == description
    assert result.transactions[0].amount == D("-100.00")
    assert not result.invalid_rows


def test_summary_rows_are_not_imported_as_movements():
    result = parse_pages([page_a([
        {"desc": "Saldo iniziale", "balance": "1.000,00"},
        {
            "date": "02/01/2026",
            "desc": "Pagamento fornitore",
            "debit": "100,00",
        },
        {"desc": "Totale dare", "debit": "100,00"},
        {"desc": "Saldo finale", "balance": "900,00"},
    ])])

    assert len(result.transactions) == 1
    assert result.balances.opening == D("1000.00")
    assert result.balances.closing == D("900.00")
    assert result.balances.total_debits == D("100.00")
