"""Controlli di quadratura indipendenti dal formato bancario."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

BALANCE_OK = "ok"
BALANCE_MISMATCH = "mismatch"
BALANCE_NOT_AVAILABLE = "not_available"


@dataclass(frozen=True)
class StatementBalances:
    opening: Decimal | None = None
    closing: Decimal | None = None
    period_start: dt.date | None = None
    period_end: dt.date | None = None
    total_debits: Decimal | None = None
    total_credits: Decimal | None = None

    def to_dict(self) -> dict:
        def money(value: Decimal | None) -> str | None:
            return format(value, "f") if value is not None else None

        return {
            "opening": money(self.opening),
            "closing": money(self.closing),
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "total_debits": money(self.total_debits),
            "total_credits": money(self.total_credits),
        }


@dataclass(frozen=True)
class BalanceCheck:
    status: str = BALANCE_NOT_AVAILABLE
    expected: Decimal | None = None
    actual: Decimal | None = None
    difference: Decimal | None = None
    debit_credit_inversion_suspected: bool = False
    totals_status: str = BALANCE_NOT_AVAILABLE
    running_balance_status: str = BALANCE_NOT_AVAILABLE

    def to_dict(self) -> dict:
        def money(value: Decimal | None) -> str | None:
            return format(value, "f") if value is not None else None

        return {
            "status": self.status,
            "expected": money(self.expected),
            "actual": money(self.actual),
            "difference": money(self.difference),
            "debit_credit_inversion_suspected": self.debit_credit_inversion_suspected,
            "totals_status": self.totals_status,
            "running_balance_status": self.running_balance_status,
        }



def calculate_balance(
    amounts: Sequence[Decimal],
    balances: StatementBalances,
    *,
    debit_credit_layout: bool = False,
) -> BalanceCheck:
    actual = sum(amounts, Decimal("0.00"))
    credits = sum((a for a in amounts if a > 0), Decimal("0.00"))
    debits = -sum((a for a in amounts if a < 0), Decimal("0.00"))

    totals_status = BALANCE_NOT_AVAILABLE
    if balances.total_debits is not None or balances.total_credits is not None:
        matches = (
            balances.total_debits is None or balances.total_debits == debits
        ) and (
            balances.total_credits is None or balances.total_credits == credits
        )
        totals_status = BALANCE_OK if matches else BALANCE_MISMATCH

    if balances.opening is None or balances.closing is None:
        return BalanceCheck(
            actual=actual if amounts else None,
            totals_status=totals_status,
        )

    expected = balances.closing - balances.opening
    difference = actual - expected

    return BalanceCheck(
        status=BALANCE_OK if difference == 0 else BALANCE_MISMATCH,
        expected=expected,
        actual=actual,
        difference=difference,
        debit_credit_inversion_suspected=(
            debit_credit_layout
            and actual != 0
            and -actual == expected
        ),
        totals_status=totals_status,
    )


def calculate_running_balances(
    rows: Sequence[tuple[Decimal, Decimal | None]],
    *,
    opening: Decimal | None = None,
    closing: Decimal | None = None,
) -> tuple[str, list[int]]:
    if not rows:
        return BALANCE_NOT_AVAILABLE, []

    pairs = [
        (index, first, second)
        for index, (first, second) in enumerate(zip(rows, rows[1:]))
        if first[1] is not None and second[1] is not None
    ]

    forward = [
        (index + 1, second[1] - first[1] == second[0])
        for index, first, second in pairs
    ]

    backward = [
        (index, first[1] - second[1] == first[0])
        for index, first, second in pairs
    ]

    first_amount, first_balance = rows[0]
    last_amount, last_balance = rows[-1]

    if opening is not None:
        if first_balance is not None:
            forward.append(
                (0, opening + first_amount == first_balance)
            )
        if last_balance is not None:
            backward.append(
                (len(rows) - 1, opening + last_amount == last_balance)
            )

    if closing is not None:
        if last_balance is not None:
            forward.append(
                (len(rows) - 1, last_balance == closing)
            )
        if first_balance is not None:
            backward.append(
                (0, first_balance == closing)
            )

    if not forward and not backward:
        return BALANCE_NOT_AVAILABLE, []

    if any(
        checks and all(matched for _, matched in checks)
        for checks in (forward, backward)
    ):
        return BALANCE_OK, []

    available = [checks for checks in (forward, backward) if checks]

    checks = max(
        available,
        key=lambda items: (
            sum(matched for _, matched in items) / len(items),
            len(items),
        ),
    )

    inconsistent = sorted({
        index for index, matched in checks if not matched
    }) if any(matched for _, matched in checks) else []

    return BALANCE_MISMATCH, inconsistent
