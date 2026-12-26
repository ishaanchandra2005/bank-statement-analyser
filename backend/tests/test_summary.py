"""Printed balances and totals, with made-up figures."""

from datetime import date

from app.pipeline.parsers.summary import disagreements, printed_figures
from app.pipeline.statement import Txn


def _txns() -> list[Txn]:
    day = date(2026, 1, 5)
    return [Txn(day, day, "A", 50000, 150000), Txn(day, day, "B", -20000, 130000)]


def test_figures_are_read_after_their_labels() -> None:
    lines = [
        "Opening Balance : 1,000.00 Closing Balance 1,300.00Cr",
        "Total Debits 200.00 Total Credits 500.00",
        "Total Withdrawals",
        "Opening Balance as on 01/01/2026",
    ]
    assert printed_figures(lines) == {
        "opening": [100000],
        "closing": [130000],
        "debits": [20000],
        "credits": [50000],
    }


def test_printed_figures_are_compared_with_the_rows() -> None:
    txns = _txns()
    assert disagreements(txns, {}) is None
    assert disagreements(txns, {"opening": [100000], "debits": [20000]}) == []
    assert disagreements(txns, {"closing": [999], "credits": [1]}) == ["closing", "credits"]
    # printed on each page: any page's balance, or page totals that add up
    assert disagreements(txns, {"closing": [150000, 130000], "debits": [15000, 5000]}) == []
