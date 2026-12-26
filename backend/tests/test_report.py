"""The corpus report, with made-up results."""

from scripts import corpus_report as cr


def _row(file_id: str, status: str, **more: str) -> cr.Json:
    return {"file_id": file_id, "status": status, "bank": "A BANK", "layout_id": "l1", **more}


def test_summary_counts_different_files_and_keeps_the_three_kinds_apart() -> None:
    now = [
        _row("a", "VERIFIED"),
        _row("b", "NEEDS_FIX"),
        _row("c", "UNVERIFIABLE"),
        _row("d", "SCANNED"),
        _row("e", "VERIFIED", duplicate_of="a"),
    ]
    before = [_row("a", "NEEDS_FIX"), _row("b", "NEEDS_FIX")]
    links = [{"file_ids": "a;b"}]
    rows = {row[0]: row[1:] for row in cr.summary_rows(now, before, links)}
    assert rows["Different files"] == [2, 4]
    assert rows["Copies of another file"] == [0, 1]
    assert rows["  VERIFIED"] == [0, 1] and rows["  NEEDS_FIX"] == [2, 1]
    assert rows["Verified by their own balances"][1] == 1
    assert rows["Matched with an Orchestrator result"][1] == 2
    assert rows["  both verified and matched"][1] == 1
    assert rows["Read, but with neither"][1] == 1


def test_remaining_issues_list_every_group_that_is_not_verified() -> None:
    now = [_row("a", "VERIFIED"), _row("b", "NEEDS_FIX", cause="X"), _row("c", "SCANNED")]
    notes = [{"group": "SCANNED", "reason": "needs OCR"}]
    assert cr.remaining_rows(now, notes) == [
        ["NEEDS_FIX", "A BANK / l1 / X", 1, ""],
        ["SCANNED", "A BANK / l1 / -", 1, "needs OCR"],
    ]
