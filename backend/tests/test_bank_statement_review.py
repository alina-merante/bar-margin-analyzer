"""Test di regressione della revisione del parser bancario."""

from decimal import Decimal

import pytest

from app.services.bank_statement_common import StatementLimits
from app.services.bank_statement_parser import (
    parse_amount_text,
    StatementParseResult,
    StatementWarning,
    StatementBalances,
    BalanceCheck,
)


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        0,
        -1,
    ],
)
def test_invalid_timeout_is_rejected(value):
    with pytest.raises(ValueError):
        StatementLimits(tool_timeout_seconds=value)


@pytest.mark.parametrize(
    "value",
    ["12'34,56", "1''234,56", "123'45"],
)
def test_invalid_thousands_grouping_is_rejected(value):
    token = parse_amount_text(value)

    assert token is not None
    assert token.error == "importo_non_valido"
    assert token.value is None


@pytest.mark.parametrize(
    "value",
    ["1'234,56", "1’234,56", "1'234.56"],
)
def test_valid_thousands_grouping_is_preserved(value):
    token = parse_amount_text(value)

    assert token.error is None
    assert token.value == Decimal("1234.56")


@pytest.mark.parametrize(
    "severity, expected",
    [
        ("warning", True),
        ("review", True),
        ("info", False),
    ],
)
def test_document_warning_requires_review(severity, expected):
    result = StatementParseResult(
        layout_recognized=True,
        page_count=1,
        transactions=[],
        invalid_rows=[],
        warnings=[
            StatementWarning(
                code="test_warning",
                message="Avviso sintetico",
                severity=severity,
            )
        ],
        balances=StatementBalances(),
        balance_check=BalanceCheck(),
        ocr_pages=(),
        completeness="complete",
    )

    assert result.needs_review is expected
