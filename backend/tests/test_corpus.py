"""The corpus run, with made-up statements."""

import os
from pathlib import Path

from scripts import run_corpus as rc
from scripts.generate_statements import make_entries, make_statement
from tests.pdfs import make_pdf


def _result(**changes: int | str) -> rc.Json:
    start = {"rows": 10, "accounts": 1, "checked": 9, "breaks": 0, "bank": "SBI"}
    start |= {"dropped_amount": 0, "dropped_type": 0, "dropped_date": 0}
    return start | changes


def test_status_of_a_file_that_was_read() -> None:
    assert rc.judge(_result(), None) == (rc.VERIFIED, "")
    assert rc.judge(_result(), []) == (rc.VERIFIED, "")
    assert rc.judge(_result(breaks=1, dropped_type=2), None) == (
        rc.NEEDS_FIX,
        "BALANCE_BREAKS+DROPPED_ROWS",
    )
    assert rc.judge(_result(checked=5), None) == (rc.NEEDS_FIX, "SOME_ROWS_WITHOUT_BALANCE")
    assert rc.judge(_result(), ["closing"]) == (rc.NEEDS_FIX, "PRINTED_CLOSING_DIFFERS")
    assert rc.judge(_result(checked=0), None) == (rc.UNVERIFIABLE, "NO_BALANCE_OR_TOTALS")
    assert rc.judge(_result(checked=0), []) == (rc.VERIFIED, "BY_PRINTED_TOTALS")
    assert rc.judge(_result(bank="UNKNOWN BANK"), None) == (rc.UNKNOWN_BANK, "")
    # The balances prove every amount; only the day of some rows is not printed.
    undated = _result(uncertain_dates=2)
    assert rc.judge(undated, None) == (rc.VERIFIED, "DATE_OF_SOME_ROWS_NOT_PRINTED")
    assert rc.judge(undated | {"breaks": 1}, None) == (rc.NEEDS_FIX, "BALANCE_BREAKS")


def test_layout_id_ignores_case_digits_and_spacing() -> None:
    first = rc.layout_id(["Txn Date", "Withdrawal (Dr.)", "Balance"], "grid")
    assert first == rc.layout_id(["TXN  DATE", "withdrawal dr", "Balance 1"], "grid")
    assert first != rc.layout_id(["Txn Date", "Withdrawal (Dr.)", "Balance"], "words")
    assert rc.layout_id([], "none") == ""


def test_files_are_read_in_workers_and_bad_ones_do_not_stop_the_run(tmp_path: Path) -> None:
    good, bad, photo = tmp_path / "good.pdf", tmp_path / "bad.pdf", tmp_path / "photo.jpg"
    good.write_bytes(make_statement("sbi", make_entries()))
    bad.write_bytes(b"not a pdf at all")
    photo.write_bytes(b"\xff\xd8\xff\xe0 pretend photo")
    scan, locked = tmp_path / "scan.pdf", tmp_path / "locked.pdf"
    scan.write_bytes(make_pdf("ss"))
    locked.write_bytes(make_pdf("t", password="secret"))
    tasks = [(path.stem, str(path), "") for path in (good, bad, photo, scan, locked)]
    results = dict(rc.run_all(tasks, workers=2, limit=120))
    assert results["good"]["status"] == rc.VERIFIED
    assert results["good"]["rows"] == len(make_entries())
    assert results["good"]["bank"] == "STATE BANK OF INDIA"
    assert len(results["good"]["layout_id"]) == 8
    assert (results["bad"]["status"], results["bad"]["cause"]) == (rc.CORRUPT, "NOT_PDF")
    assert (results["photo"]["status"], results["photo"]["cause"]) == (rc.SCANNED, "IMAGE")
    assert (results["scan"]["status"], results["scan"]["pages"]) == (rc.SCANNED, 2)
    assert (results["locked"]["status"], results["locked"]["cause"]) == (
        rc.WRONG_PASSWORD,
        "NONE_GIVEN",
    )


def test_a_file_over_the_time_limit_is_a_timeout(tmp_path: Path) -> None:
    stuck, good = tmp_path / "stuck.pdf", tmp_path / "good.pdf"
    os.mkfifo(stuck)  # reading it never ends, as nothing writes to it
    good.write_bytes(make_statement("sbi", make_entries()))
    tasks = [("stuck", str(stuck), ""), ("good", str(good), "")]
    results = dict(rc.run_all(tasks, workers=1, limit=1.5))
    assert results["stuck"]["status"] == rc.TIMEOUT
    assert results["good"]["status"] == rc.VERIFIED  # the worker was replaced


def test_two_runs_are_compared() -> None:
    before = {"a": _result(file_id="a", status=rc.VERIFIED), "b": _result(status=rc.NO_TABLE)}
    now = {"a": _result(status=rc.NEEDS_FIX, breaks=2), "b": _result(status=rc.VERIFIED)}
    text = rc.compare(now, before)
    assert "2 files changed status, 1 of them were VERIFIED" in text
    assert "1 files differ in rows" in text
