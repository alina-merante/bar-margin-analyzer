from test_bank_statement_parser import (
    page_a, parse_pages, text, codes, D,
)


def make_page(amount=None):
    row = {
        "date": "02/01/2026",
        "value": "02/01/2026",
        "desc": "Pagamento fornitore",
    }

    if amount is not None:
        row["debit"] = amount

    page = page_a([row])
    y = max(item["y"] for item in page["items"])
    return page, y


def test_nearby_amount_requires_review():
    page, y = make_page()
    page["items"].append(
        text(420, y + 11, "42,00", align="right")
    )

    result = parse_pages([page])

    assert len(result.transactions) == 1
    assert result.transactions[0].amount == D("-42.00")
    assert "importo_su_riga_successiva" in codes(
        result.transactions[0]
    )
    assert result.needs_review


def test_distant_amount_is_not_associated():
    page, y = make_page()
    page["items"].append(
        text(420, y + 100, "42,00", align="right")
    )

    result = parse_pages([page])

    assert not result.transactions
    assert result.invalid_rows
    assert result.needs_review


def test_nearby_balance_requires_review():
    page, y = make_page("42,00")
    page["items"].append(
        text(555, y + 11, "958,00", align="right")
    )

    result = parse_pages([page])

    assert len(result.transactions) == 1
    assert result.transactions[0].running_balance == D("958.00")
    assert "saldo_su_riga_successiva" in codes(
        result.transactions[0]
    )
    assert result.needs_review


def test_distant_balance_is_not_associated():
    page, y = make_page("42,00")
    page["items"].append(
        text(555, y + 100, "958,00", align="right")
    )

    result = parse_pages([page])

    assert len(result.transactions) == 1
    assert result.transactions[0].running_balance is None
    assert result.invalid_rows
    assert result.needs_review


def test_ambiguous_balance_is_not_associated():
    page, y = make_page("42,00")
    page["items"].append(
        text(555, y + 11, "1.234", align="right")
    )

    result = parse_pages([page])

    assert len(result.transactions) == 1
    assert result.transactions[0].running_balance is None
    assert result.invalid_rows
    assert result.needs_review
