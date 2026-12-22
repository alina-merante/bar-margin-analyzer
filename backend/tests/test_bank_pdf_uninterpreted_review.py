import pytest

from test_bank_statement_parser import (
    parse_pages, text, parser,
)


@pytest.mark.parametrize("amount", [
    "12,50",
    "-120,00",
    "1.234",
    "12,34,56",
])
def test_unrecognized_movement_is_preserved(amount):
    page = {
        "width": 595,
        "height": 842,
        "items": [
            text(40, 100, "03/01/2026"),
            text(120, 100, "Pagamento fornitore"),
            text(300, 100, amount),
        ],
    }

    result = parse_pages([page])

    assert result.completeness == parser.UNRECOGNIZED
    assert not result.transactions
    assert len(result.invalid_rows) == 1

    row = result.invalid_rows[0]
    assert row.code == "movimento_non_interpretato"
    assert row.page == 1
    assert result.needs_review


def test_generic_text_is_not_classified_as_movement():
    page = {
        "width": 595,
        "height": 842,
        "items": [
            text(40, 100, "Gentile cliente"),
            text(40, 120, "Informazioni sul conto corrente"),
        ],
    }

    result = parse_pages([page])

    assert not result.transactions
    assert not result.invalid_rows
