from decimal import Decimal

import pytest

from app.services.bank_balance import calculate_running_balances


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("scenario", [
    "correct",
    "wrong_first_amount",
    "wrong_opening",
    "wrong_closing",
])
def test_running_balance_boundaries(reverse, scenario):
    opening = Decimal("1000.00")
    closing = Decimal("1200.00")

    rows = [
        (Decimal("-100.00"), Decimal("900.00")),
        (Decimal("500.00"), Decimal("1400.00")),
        (Decimal("-200.00"), Decimal("1200.00")),
    ]

    if scenario == "wrong_first_amount":
        rows[0] = (Decimal("-50.00"), Decimal("900.00"))
    elif scenario == "wrong_opening":
        opening = Decimal("1100.00")
    elif scenario == "wrong_closing":
        closing = Decimal("1300.00")

    if reverse:
        rows.reverse()

    status, inconsistent = calculate_running_balances(
        rows,
        opening=opening,
        closing=closing,
    )

    if scenario == "correct":
        assert status == "ok"
        assert inconsistent == []
    else:
        assert status == "mismatch"

        expected_index = (
            2 if scenario == "wrong_closing" else 0
        )

        if reverse:
            expected_index = 2 - expected_index

        assert inconsistent == [expected_index]


@pytest.mark.parametrize("amount, expected", [
    ("100.00", "ok"),
    ("50.00", "mismatch"),
])
def test_single_movement_with_balances(amount, expected):
    status, _ = calculate_running_balances(
        [(Decimal(amount), Decimal("1100.00"))],
        opening=Decimal("1000.00"),
        closing=Decimal("1100.00"),
    )

    assert status == expected


def test_running_balances_without_reference_values():
    status, inconsistent = calculate_running_balances([
        (Decimal("100.00"), None),
        (Decimal("-50.00"), None),
    ])

    assert status == "not_available"
    assert inconsistent == []
