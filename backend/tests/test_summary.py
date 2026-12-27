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
    # A total added up in floating point is a paisa off; a balance never is.
    assert disagreements(txns, {"debits": [20001]}) == []
    assert disagreements(txns, {"debits": [20002]}) == ["debits"]
    assert disagreements(txns, {"opening": [100001]}) == ["opening"]
    # printed on each page: any page's balance, or page totals that add up
    assert disagreements(txns, {"closing": [150000, 130000], "debits": [15000, 5000]}) == []


def test_dr_before_the_next_label_is_not_the_sign_of_the_figure() -> None:
    lines = ["Opening Balance : 1,000.00 Dr Count : 3 Dr amount : 200", "Closing Balance 5.00 Dr"]
    assert printed_figures(lines) == {"opening": [100000], "closing": [-500]}


def test_a_closing_balance_that_contradicts_the_printed_totals_is_the_statements_own() -> None:
    txns = _txns()
    figures = {"opening": [100000], "debits": [20000], "credits": [50000], "closing": [999]}
    assert disagreements(txns, figures) == []
    assert disagreements(txns, figures | {"debits": [1]}) == ["debits", "closing"]
    assert disagreements(txns, {"opening": [100000], "closing": [999]}) == ["closing"]


def test_a_total_of_a_long_statement_may_drift_by_rounding() -> None:
    day = date(2026, 1, 5)
    # 2,500 debits of 40,000.00 each: 10 crore rupees in all
    txns = [Txn(day, day, "A", -4_000_000, 0) for _ in range(2500)]
    total = 2500 * 4_000_000
    assert disagreements(txns, {"debits": [total + 60]}) == []  # sixty paise off
    assert disagreements(txns, {"debits": [total + 100_000]}) == ["debits"]  # 1,000 rupees
    # a short statement is still held to the paisa
    assert disagreements(_txns(), {"debits": [20002]}) == ["debits"]
