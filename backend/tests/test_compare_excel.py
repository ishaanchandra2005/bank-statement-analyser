"""Comparing two workbooks, with made-up cells."""

from datetime import date, datetime

from scripts import compare_excel as ce


def test_cells_must_be_exactly_the_same() -> None:
    assert ce.exact(5) == ce.exact(5.0)
    assert ce.exact(10.004) == ce.exact(10.0)  # the same paise
    assert ce.exact(10.01) != ce.exact(10.0)
    assert ce.exact("5") != ce.exact(5)
    assert ce.exact(True) != ce.exact(1)
    assert ce.exact(datetime(2026, 1, 2, 9, 30)) == ce.exact(date(2026, 1, 2))
    assert ce.exact("") is None and ce.exact(None) is None


def test_examples_show_shapes_only() -> None:
    assert ce.masked("UPI/Ravi K/9876.50") == "'aaa/aaaa a/9999.99'"
    assert ce.masked(1234.5) == "9999.9"


def test_a_sheet_is_compared_cell_by_cell_and_by_column() -> None:
    theirs = [["Date", "Amount"], [date(2026, 1, 1), 10.0], [date(2026, 1, 2), 20.0]]
    ours = [["Date", "Amount"], [date(2026, 1, 1), 10.0], [date(2026, 1, 2), 25.0], ["x", None]]
    result = ce.Result("case")
    ce.compare_sheet(result, "S", theirs, ours, show=True)
    assert result.cells == {("S", "A Date"): [3, 4], ("S", "B Amount"): [2, 3]}
    assert result.same_headings == {"S": True} and result.same_row_count == {"S": False}
    assert result.examples[0] == ("S", 3, "B", "99.9", "99.9")


def test_a_missing_sheet_counts_as_all_different() -> None:
    result = ce.Result("case")
    ce.compare_sheet(result, "S", [["Total", 5]], [], show=False)
    assert result.cells == {("S", "A Total"): [0, 1], ("S", "B"): [0, 1]}
    assert "ALL CELLS" in ce.report([result])


def test_transactions_are_also_counted_in_any_order() -> None:
    head = ["Date", "Narration", "Credit", "Debit", "Balance"]
    theirs = [
        head,
        [datetime(2026, 1, 1), "A  B", 10.0, None, 110.0],
        ["2026-01-02", "C", 0, 5, 105],
    ]
    ours = [head, ["2026-01-02", "C", None, -5.0, 105.0], [datetime(2026, 1, 1), "AB", 10, 0, 111]]
    assert ce.transaction_counts(theirs, ours) == (2, 2, 2, 1, 1)
